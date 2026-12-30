"""CSV import: read any inventory file, match its headings, flag duplicates, then save.

A file may have one row per component (the hostname repeats), one row per server with a column
for each component, or a mix. Everything ends up as a hostname with its components inside it.
Nothing here saves anything: `build` works out a plan, and `apply` puts it into the data given.
"""
import calendar
import csv
import hashlib
import io
import json
import re
import uuid
from datetime import date, timedelta

from .store import MAX_TEXT, Problem, Store, _col

MAX_BYTES = 20 * 1024 * 1024
MAX_ROWS = 50_000
# In a column that stands for one component, these mean "not installed" and "installed, no version".
ABSENT = {"", "-", "–", "—", "n/a", "na", "#n/a", "nil", "null", "none", "no", "n", "0", "false",
          "not installed", "not applicable"}
PRESENT = {"yes", "y", "x", "true", "installed", "✓", "✔"}
# In a date, number, choice or component name, these mean "nothing recorded".
BLANK = {"-", "–", "—", "n/a", "na", "#n/a", "nil", "null", "none", "tbc", "tbd", "unknown"}

WORDS = {
    "server": {
        "hostname": "hostname|host name|host|server|server name|servername|computer name|machine name|node|node name|device name|vm name",
        "ip_address": "ip address|ip|ip addr|ipv4|ipv4 address|primary ip|server ip|host ip",
        "environment": "environment|env|server environment",
        "location": "location|site|data centre|data center|datacentre|datacenter|dc",
        "owner": "owner team|owner|team|support team|system owner|server owner|owned by",
        "status": "status|state|server status",
        "warranty_end": "hardware warranty end|warranty end|warranty|warranty expiry|warranty end date|warranty expiry date|hardware warranty",
        "notes": "notes|remarks|remark|comments|comment",
    },
    "component": {
        "name": "component|component name|application|application name|app|app name|software|software name|package|package name|product|product name|application component|installed software",
        "type": "type|component type|category|software type|application type",
        "version": "version|component version|application version|app version|software version|product version|current version|installed version|ver",
        "vendor": "vendor|publisher|manufacturer|supplier",
        "end_of_support": "end of support|end of support date|eos|eos date|eol|eol date|end of life|end of life date|eosl|eosl date|expiry|expiry date|support end|support end date|support expiry",
        "notes": "notes|remarks|remark|comments|comment",
    },
}
WORDS = {t: {k: set(v.split("|")) for k, v in f.items()} for t, f in WORDS.items()}
PRODUCTS = set("""docker podman kubernetes k8s containerd apache httpd tomcat nginx openssl openssh java jdk jre
 python php perl node nodejs dotnet iis oracle mysql mariadb postgres postgresql sql mssql mongodb redis db2 sybase
 bmc nbu netbackup veritas commvault splunk zabbix nagios crowdstrike symantec mcafee qualys tanium ansible
 puppet websphere weblogic jboss rabbitmq kafka elasticsearch agent agents antivirus glibc kernel""".split())
VERSION_TAIL = re.compile(r"^(.+?)[\s_\-]+(?:version|ver|release)\.?$", re.I)
EXPIRY_TAIL = re.compile(r"^(.+?)[\s_\-]+(?:end[\s_]of[\s_](?:support|life)|eosl?|eol|support[\s_]end|expiry)"
                         r"(?:[\s_]date)?$", re.I)


# ---- reading the file ------------------------------------------------------
def parse(raw):
    """All rows of the file as lists of text. Row 1 of the file is item 0."""
    if len(raw) > MAX_BYTES:
        raise Problem("The file is larger than 20 MB. Split it into smaller files.", 413)
    if raw[:2] == b"PK" or raw[:4] == b"\xd0\xcf\x11\xe0":
        raise Problem("This is an Excel workbook. Open it in Excel, choose Save As, pick "
                      "CSV UTF-8, then import that file.")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        order = ["utf-16"]
    else:
        order = ["utf-8-sig", "cp1252", "latin-1"]
    for enc in order:
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Problem("The file's text could not be read. Save it again as CSV UTF-8.")
    if "\0" in text:
        raise Problem("This does not look like a CSV file.")
    sep = None
    m = re.match(r"sep=(.)\r?\n", text)  # a line Excel adds for its own use
    if m:
        sep = m[1]
    if sep is None:
        def width(d):
            try:
                rows = [r for _, r in zip(range(30), csv.reader(io.StringIO(text, newline=""), delimiter=d))]
            except csv.Error:
                return 0
            return sum(len(r) for r in rows if len(r) > 1)
        sep = max(",;\t|", key=width)
    rows = []
    try:
        for r in csv.reader(io.StringIO(text, newline=""), delimiter=sep):
            # The portal's own extracts put ' before text that a spreadsheet could run as a formula.
            rows.append([re.sub(r"^'(?=[=+\-@])", "", c.replace("\xa0", " ").strip()) for c in r])
            if len(rows) > MAX_ROWS + 50:
                raise Problem(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    except csv.Error as e:
        raise Problem(f"The file could not be read near row {len(rows) + 1} ({e}).")
    if m:
        rows[0] = []
    if not any(any(r) for r in rows):
        raise Problem("The file is empty.")
    return rows


def headings(rows, header_row=None):
    """(number of the heading row, headings, [(row number, cells)])"""
    filled = [sum(1 for c in r if c) for r in rows]
    if header_row is None:  # titles above the table fill fewer cells than the table does
        top = max(filled[:50])
        header_row = next((i + 1 for i, n in enumerate(filled[:50]) if n and n * 2 > top), 1)
    if type(header_row) is not int or not 1 <= header_row <= len(rows):
        raise Problem("The heading row number is outside the file.")
    body = [(i + 1, r) for i, r in enumerate(rows) if i >= header_row and any(r)]
    if not body:
        raise Problem("There are no rows below the headings.")
    size = max(len(rows[header_row - 1]), max(len(r) for _, r in body))
    head = rows[header_row - 1] + [""] * (size - len(rows[header_row - 1]))
    head = [h[:200] or f"Column {i + 1}" for i, h in enumerate(head)]
    return header_row, head, [(n, r + [""] * (size - len(r))) for n, r in body]


def words(text):
    return re.sub(r"[\W_]+", " ", text.casefold()).strip()


def suggest(columns, head):
    """Best guess of where each heading belongs. The person can change every one."""
    ids = {t: {c["id"] for c in columns[t]} for t in columns}

    def match(table, h):
        for c in columns[table]:
            if words(c["label"]) == h:
                return f"{table}:{c['id']}"
        for id, known in WORDS[table].items():
            if h in known and id in ids[table]:
                return f"{table}:{id}"

    norm = [words(h) for h in head]
    long = any(match("component", h) == "component:name" for h in norm)
    out, used = [], set()
    for text, h in zip(head, norm):
        found = {"to": "skip"}
        options = [match("component", h), match("server", h)] if long else [match("server", h)]
        to = next((o for o in options if o and o not in used), None)
        tail, field = VERSION_TAIL.match(text), "version"
        if not tail:
            tail, field = EXPIRY_TAIL.match(text), "end_of_support"
        name = tail[1].strip() if tail else ""
        if to:
            found = {"to": to}
        elif h in ("os", "operating system", "os name"):
            found = {"to": "wide", "name": "Operating system", "field": "name"}
        elif words(name) in ("os", "operating system"):
            found = {"to": "wide", "name": "Operating system", "field": field}
        elif name and words(name) not in ("server", "hardware", "host", "component", "application", "software"):
            found = {"to": "wide", "name": name, "field": field}
        elif PRODUCTS & set(h.split()):
            found = {"to": "wide", "name": text, "field": "version"}
        key = found["to"] if found["to"] != "wide" else (words(found["name"]), found["field"])
        if key in used:
            found = {"to": "skip"}
        elif key != "skip":
            used.add(key)
        out.append(found)
    return out


SLASHED = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?:[ T,].*)?")


def date_order(body):
    """How dates like 03/04/2027 are written: dmy, mdy, unclear (either fits), or none."""
    seen = first = second = False
    for _, r in body:
        for c in r:
            m = SLASHED.fullmatch(c) if len(c) < 40 else None
            if m:
                a, b = int(m[1]), int(m[2])
                if (a > 12) != (b > 12) and max(a, b) <= 31:
                    first, second = first or a > 12, second or b > 12
                seen = seen or (0 < a <= 31 and 0 < b <= 31)
    if first != second:
        return "dmy" if first else "mdy"
    return "unclear" if seen else "none"


def look(data, raw, header_row=None):
    """What the matching step needs."""
    row, head, body = headings(parse(raw), header_row)
    samples = []
    for i in range(len(head)):
        seen = dict.fromkeys(r[i][:80] for _, r in body if r[i])
        samples.append(list(seen)[:3])
    return {"header_row": row, "headings": head, "samples": samples, "rows": len(body),
            "suggested": suggest(data["columns"], head), "date_order": date_order(body)}


# ---- single values ----------------------------------------------------------
MONTHS = {m.casefold(): i for names in (calendar.month_name, calendar.month_abbr)
          for i, m in enumerate(names) if m}
MONTHS["sept"] = 9


def read_date(text, order):
    """ISO date, or None when the text is not a date we can be sure of."""
    t = text.strip()
    try:
        m = re.fullmatch(r"(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})(?:[ T].*)?", t)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        if m := re.fullmatch(r"(\d{4})(\d\d)(\d\d)", t):
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        year = lambda y: int(y) + (2000 if len(y) == 2 else 0)
        m = SLASHED.fullmatch(t)
        if m:
            a, b = int(m[1]), int(m[2])
            d, mo = (b, a) if order == "mdy" else (a, b)
            return date(year(m[3]), mo, d).isoformat()
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[ \-/]*([A-Za-z]+)\.?[ \-/,]*(\d{4}|\d{2})", t)
        if m and m[2].casefold() in MONTHS:
            return date(year(m[3]), MONTHS[m[2].casefold()], int(m[1])).isoformat()
        m = re.fullmatch(r"([A-Za-z]+)\.? +(\d{1,2})(?:st|nd|rd|th)?,? +(\d{4})", t)
        if m and m[1].casefold() in MONTHS:
            return date(int(m[3]), MONTHS[m[1].casefold()], int(m[2])).isoformat()
        if re.fullmatch(r"\d{5}", t) and 36526 <= int(t) <= 73050:  # Excel's day number, 2000 to 2099
            return (date(1899, 12, 30) + timedelta(days=int(t))).isoformat()
    except ValueError:
        pass
    return None


def same_name(text):
    """Component names that differ only in case, spacing or punctuation are the same."""
    return re.sub(r"[^\w+#]+|_+", " ", text.casefold()).strip() or text.casefold()


def same_version(text):
    return re.sub(r"^v(?:er(?:sion)?)?[. ]*(?=\d)", "", " ".join(text.casefold().split()))


# ---- the plan -----------------------------------------------------------------
class Plan:
    def __init__(self, data, options):
        self.columns = data["columns"]
        self.cols = {t: {c["id"]: c for c in data["columns"][t]} for t in data["columns"]}
        self.order = options.get("date_order")
        self.add_choices = options.get("add_choices", True) is not False
        self.items = []
        self.new_choices = {}  # (table, column id): [choices]
        self.new_columns = []

    def value(self, table, id, raw, issues):
        """Clean one cell. What can't be used is left blank and noted, never guessed."""
        c = self.cols[table][id]
        if not raw or (c["type"] != "text" and raw.casefold() in BLANK
                       and raw.casefold() not in [o.casefold() for o in c["options"]]):
            return ""
        shown = raw if len(raw) <= 60 else raw[:57] + "..."
        if len(raw) > MAX_TEXT:
            issues.append(f"{c['label']} is longer than {MAX_TEXT} characters, so it is left blank.")
            return ""
        if c["type"] == "date":
            v = read_date(raw, self.order)
            if not v:
                issues.append(f"{c['label']} “{shown}” can't be read as a date, so it is left blank.")
            return v or ""
        if c["type"] == "number":
            v = re.sub(r",(?=\d{3}(\D|$))", "", raw)
            if not re.fullmatch(r"-?\d+(\.\d+)?", v):
                issues.append(f"{c['label']} “{shown}” is not a number, so it is left blank.")
                return ""
            return v
        if c["type"] == "choice":
            for o in c["options"]:
                if o.casefold() == raw.casefold():
                    return o
            if self.add_choices:
                c["options"].append(raw)
                self.new_choices.setdefault((table, id), []).append(raw)
                return raw
            issues.append(f"{c['label']} “{shown}” is not one of its choices, so it is left blank.")
            return ""
        return raw

    def missing(self, table, values):
        return [c["label"] for c in self.columns[table] if c["required"] and not values.get(c["id"])]

    def diff(self, table, new, old, skip=()):
        """Fields where the file has a value and the portal has a different one."""
        return {k: v for k, v in new.items() if v and k not in skip and old.get(k, "") != v}

    def say(self, table, changes, old):
        return "; ".join(f"{self.cols[table][k]['label']}: portal has {old.get(k) or 'nothing'}, file has {v}"
                         for k, v in changes.items())


def _targets(plan, options, head):
    """Turn the chosen matches into lists of (cell position, column id), creating new columns."""
    chosen = options.get("columns")
    if not isinstance(chosen, list) or len(chosen) != len(head) or not all(isinstance(c, dict) for c in chosen):
        raise Problem("The column matches don't fit this file. Choose the file again.")
    out = {"server": [], "component": []}
    wide, used = {}, {}
    for i, c in enumerate(chosen):
        to = str(c.get("to") or "skip")
        if to == "skip":
            continue
        kind, _, id = to.partition(":")
        if to == "wide":
            name = " ".join(str(c.get("name") or "").split())
            id = str(c.get("field") or "version")
            if not name or len(name) > 200:
                raise Problem(f"Give the component in column “{head[i]}” a name.")
            if id not in plan.cols["component"]:
                raise Problem(f"Choose what column “{head[i]}” holds.")
            key = ("wide", same_name(name), id)
            wide.setdefault(same_name(name), {"name": name, "cells": []})["cells"].append((i, id))
        elif kind == "new" and id in out:
            type = c.get("type")
            expiry = type == "expiry"
            fields = Store._column_fields(plan.columns[id], {"label": c.get("label") or head[i], "expiry": expiry},
                                          "date" if expiry else type)
            if type not in ("text", "date", "expiry"):
                raise Problem("Choose a type for the new column.")
            col = _col("c_" + uuid.uuid4().hex[:8], "", "date" if expiry else type)
            col.update(fields)
            plan.columns[id].append(col)
            plan.cols[id][col["id"]] = col
            plan.new_columns.append({"table": id, "label": col["label"]})
            key = (id, col["id"])
            out[id].append((i, col["id"]))
        elif kind in out and id in plan.cols[kind]:
            key = (kind, id)
            out[kind].append((i, id))
        else:
            raise Problem("A column was changed or deleted in the portal. Choose the file again.", 409)
        if key in used:
            raise Problem(f"“{head[used[key]]}” and “{head[i]}” both go to the same place. Change one of them.")
        used[key] = i
    if ("server", "hostname") not in used:
        raise Problem("Choose which column holds the hostname.")
    if out["component"] and ("component", "name") not in used:
        raise Problem("Choose which column holds the component's name, or don't import the component details.")
    return out, list(wide.values())


def _wide(plan, group, cells):
    """The component described by the columns that stand for it, or None if not installed."""
    raw = {id: cells[i] for i, id in group["cells"]}
    if "version" in raw:
        v = raw["version"]
        if v.casefold() in ABSENT - {""}:
            return None
        if v.casefold() in PRESENT:
            raw["version"] = ""
        elif v.casefold().startswith(group["name"].casefold() + " "):  # "Docker 24.0" under Docker
            raw["version"] = v[len(group["name"]):].strip()
        installed = bool(v)
    else:
        installed = False
    if "name" in raw and raw["name"].casefold() in ABSENT:
        raw["name"] = ""
    if not installed and not any(v and v.casefold() not in ABSENT for v in raw.values()):
        return None
    if raw.get("name"):
        for o in plan.cols["component"]["type"]["options"]:
            if o.casefold() == group["name"].casefold():
                raw.setdefault("type", o)
    raw["name"] = raw.get("name") or group["name"]
    return raw


def build(data, raw, options):
    """Work out what an import would do. Adds new columns and choices to `data`; saves nothing."""
    plan = Plan(data, options)
    _, head, body = headings(parse(raw), options.get("header_row"))
    if len(body) > MAX_ROWS:
        raise Problem(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    to, wide = _targets(plan, options, head)
    host_at = next(i for i, id in to["server"] if id == "hostname")
    fill_down = options.get("fill_down") is True
    hosts, orphans, last = {}, [], ""

    def problem(n, host, text, name=""):
        return {"key": f"p:{n}:{name}", "kind": "row", "row": n, "host": host, "name": name, "values": {},
                "flag": "problem", "notes": [text], "issues": [], "actions": [], "action": "skip"}

    # 1. Gather every row under its hostname.
    for n, cells in body:
        host = cells[host_at] or (last if fill_down else "")
        last = host
        if not host or len(host) > MAX_TEXT:
            orphans.append(problem(n, "", "No hostname on this row. If it belongs to the row above, tick the "
                                   "blank hostname option under Match the columns." if not host else "The hostname is too long."))
            continue
        h = hosts.setdefault(host.casefold(), {"host": host, "row": n, "values": {}, "from": {}, "issues": [],
                                               "components": [], "repeats": [], "problems": []})
        found = []
        for i, id in to["server"]:
            if id == "hostname":
                continue
            v = plan.value("server", id, cells[i], found)
            if v and id not in h["values"]:
                h["values"][id], h["from"][id] = v, n
            elif v and v.casefold() != h["values"][id].casefold():
                found.append(f"{plan.cols['server'][id]['label']}: row {h['from'][id]} has {h['values'][id]} "
                             f"and row {n} has {v}. The first is used.")
        for text in found:
            if text not in h["issues"]:
                h["issues"].append(text)

        listed = {id: cells[i] for i, id in to["component"]}
        if listed.get("name", "").casefold() in BLANK:
            listed["name"] = ""
        if any(listed.values()) and not listed["name"]:
            if any(v.casefold() not in BLANK for v in listed.values() if v):
                h["problems"].append(problem(n, h["host"], "This row has component details but no component name."))
            listed = {}
        rows = [(listed, "row")] if listed.get("name") else []
        if not rows and n != h["row"]:
            h["repeats"].append(n)
        rows += [(w, str(k)) for k, g in enumerate(wide) if (w := _wide(plan, g, cells))]
        for raw_values, slot in rows:
            issues = []
            values = {id: v for id, r in raw_values.items() if (v := plan.value("component", id, r, issues))}
            c = {"key": f"c:{n}:{slot}", "row": n, "slot": slot, "values": values, "issues": issues}
            if "name" not in values:
                h["problems"].append(problem(n, h["host"], "The component name is too long.", slot))
            # With one row per component, server-wide columns just repeat on each row.
            elif slot == "row" or not to["component"] or not any(
                    o["slot"] == slot and o["values"] == values for o in h["components"]):
                h["components"].append(c)

    # 2. Compare with the rest of the file and with the portal.
    portal = {s["values"]["hostname"].casefold(): s for s in data["servers"]}
    short = {}
    for name in dict.fromkeys([s["values"]["hostname"] for s in data["servers"]] + [h["host"] for h in hosts.values()]):
        if not re.fullmatch(r"[\d.:]+", name):
            short.setdefault(name.casefold().split(".")[0], {}).setdefault(name.casefold(), name)
    for key, h in hosts.items():
        s = portal.get(key)
        values = {"hostname": h["host"], **h["values"]}
        item = {"key": "s:" + key, "kind": "server", "row": h["row"], "host": h["host"], "name": "", "values": values,
                "flag": "new", "notes": [], "issues": h["issues"], "actions": ["add", "skip"], "action": "add"}
        if s:
            changes = plan.diff("server", h["values"], s["values"])
            item.update(flag="portal", target=s["id"], changes=changes, action="skip",
                        actions=["skip", "update"] if changes else ["skip"])
            item["notes"].append(plan.say("server", changes, s["values"]) if changes
                                 else "This hostname is already in the portal. Its new components go inside it.")
        else:
            lost = plan.missing("server", values)
            if lost:
                item.update(flag="problem", actions=[], action="skip")
                item["notes"].append(f"{', '.join(lost)} must be filled in for every server.")
            else:
                near = [v for k, v in short.get(key.split(".")[0], {}).items() if k != key]
                if near:
                    item["flag"] = "possible"
                    item["notes"].append(f"This may be the same server as {', '.join(near[:3])}.")
        plan.items.append(item)
        for n in h["repeats"]:
            plan.items.append({"key": f"r:{n}", "kind": "server", "row": n, "host": h["host"], "name": "",
                               "values": {"hostname": h["host"]}, "flag": "file", "issues": [], "actions": ["skip"],
                               "action": "skip", "notes": [f"This hostname is already on row {h['row']}."]})
        _components(plan, h, s["components"] if s else [])
        plan.items += h["problems"]
    plan.items += orphans
    return plan


def _components(plan, h, existing):
    ident = lambda v: (same_name(v["name"]), same_version(v.get("version", "")))
    exact, first, claimed, by_name, unsettled = {}, {}, set(), {}, []
    for c in existing:
        exact.setdefault(ident(c["values"]), c)
        by_name.setdefault(same_name(c["values"]["name"]), []).append(c)
    items = []
    for c in h["components"]:
        v = c["values"]
        k = ident(v)
        item = {"key": c["key"], "kind": "component", "row": c["row"], "host": h["host"], "name": v["name"],
                "values": v, "flag": "new", "notes": [], "issues": c["issues"], "actions": ["add", "skip"],
                "action": "add"}
        items.append(item)
        lost = plan.missing("component", v)
        if k in first:
            before = first[k]
            other = [plan.cols["component"][f]["label"] for f in {**before["values"], **v}
                     if f not in ("name", "version") and v.get(f, "") != before["values"].get(f, "")]
            item.update(flag="file", actions=["skip", "add"], action="skip")
            item["notes"].append(f"Same as row {before['row']}" + (f", except for {', '.join(other)}." if other else "."))
        elif k in exact:
            old = exact[k]
            claimed.add(old["id"])
            changes = plan.diff("component", v, old["values"], ("name", "version"))
            item.update(flag="portal", target=old["id"], changes=changes, action="skip",
                        actions=["skip", "update"] if changes else ["skip"])
            item["notes"].append(plan.say("component", changes, old["values"]) if changes
                                 else "The portal already has this component and version on this hostname.")
        else:
            unsettled.append((item, k))
        first.setdefault(k, c)
        if lost and "add" in item["actions"]:
            item["actions"].remove("add")
            item["action"] = "skip"
            item["issues"].append(f"{', '.join(lost)} must be filled in for every component.")
            if item["flag"] == "new":
                item["flag"] = "problem"
    for item, (name, _) in unsettled:
        if item["flag"] == "problem":
            continue
        v = item["values"]
        olds = by_name.get(name, [])
        free = [c for c in olds if c["id"] not in claimed]
        others = [c for (n, _), c in first.items() if n == name and c["key"] != item["key"]]
        if olds:
            item["flag"] = "possible"
            item["notes"].append("The portal has this component with version "
                                 + " and ".join(c["values"].get("version") or "not recorded" for c in olds[:3]) + ".")
        elif others:
            item["flag"] = "possible"
            item["notes"].append("Also listed with another version on row "
                                 + ", ".join(str(c["row"]) for c in others[:3]) + ".")
        if len(free) == 1:  # the one it would replace; otherwise it is an extra version
            old = free[0]
            claimed.add(old["id"])
            changes = plan.diff("component", v, old["values"], ("name",))
            if "version" in changes:  # dates recorded for the old version don't fit the new one
                gone = [c for c in plan.columns["component"]
                        if c["expiry"] and old["values"].get(c["id"]) and not v.get(c["id"])]
                changes.update({c["id"]: "" for c in gone})
                if gone:
                    item["notes"].append(f"Updating clears {', '.join(c['label'] for c in gone)}, "
                                         "because the file gives none for the new version.")
            item.update(target=old["id"], changes=changes, action="skip",
                        actions=["skip", "update", "add"] if changes else ["skip", "add"])
    plan.items += items


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def preview(plan, data):
    return {"items": [{k: v for k, v in i.items() if k not in ("target", "changes")} for i in plan.items],
            "columns": data["columns"], "new_columns": plan.new_columns,
            "new_choices": [{"label": plan.cols[t][id]["label"], "choices": v}
                            for (t, id), v in plan.new_choices.items()]}


def apply(data, plan, decisions, filename):
    """Put the plan into `data`. Returns (counts for the person, detail for the change log)."""
    if not isinstance(decisions, dict):
        raise Problem("The choices are not in the expected form.")
    known = {i["key"]: i for i in plan.items}
    for key, action in decisions.items():
        if key not in known or action not in known[key]["actions"]:
            raise Problem("The choices don't fit this file. Check the preview again.")
        known[key]["action"] = action
    servers = {s["values"]["hostname"].casefold(): s for s in data["servers"]}
    count = {"servers_added": 0, "servers_updated": 0, "components_added": 0, "components_updated": 0}
    added, updated = [], []
    for i in plan.items:
        s = servers.get(i["host"].casefold())
        if i["action"] == "skip" or (i["kind"] == "component" and not s):
            continue  # a component goes nowhere when its server is left out
        kind = i["kind"]
        if i["action"] == "add":
            entry = {"id": uuid.uuid4().hex, "rev": 1, "values": Store._clean(data["columns"][kind], i["values"])}
            if kind == "server":
                entry["components"] = []
                data["servers"].append(entry)
                servers[i["host"].casefold()] = entry
            else:
                s["components"].append(entry)
            added.append({"hostname": i["host"], "values": entry["values"]})
        else:
            entry = s if kind == "server" else Store._find(s["components"], i["target"], "component")
            before = entry["values"]
            entry["values"] = Store._clean(data["columns"][kind], {**before, **i["changes"]})
            entry["rev"] += 1
            updated.append({"hostname": i["host"], "before": before, "after": entry["values"]})
        count[f"{kind}s_{'added' if i['action'] == 'add' else 'updated'}"] += 1
    if not added and not updated:
        raise Problem("Nothing is selected to import.")
    for (table, id), choices in plan.new_choices.items():  # keep only choices that were really used
        used = {r.get(id) for r in Store._rows(data, table)}
        col = plan.cols[table][id]
        col["options"] = [o for o in col["options"] if o not in choices or o in used]
    return count, {"file": filename, **count, "new_columns": plan.new_columns, "added": added, "updated": updated}
