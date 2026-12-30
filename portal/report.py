"""The obsolescence report: which dated items expire when, plus the extracts."""
import csv
import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .store import Problem

STATUS = {
    "expired": "Expired",
    "soon": "Within 90 days",
    "next": "91 to 180 days",
    "later": "Over 180 days",
    "nodate": "No date recorded",
}
WINDOWS = {"all", "expired", "30", "90", "91-180", "180", "365", "later", "nodate", "custom"}


def status_of(days):
    if days is None:
        return "nodate"
    if days < 0:
        return "expired"
    return "soon" if days <= 90 else "next" if days <= 180 else "later"


def all_items(data, today):
    """One item per component, plus one per filled extra date marked "track expiry"."""
    out = []
    scol, ccol = data["columns"]["server"], data["columns"]["component"]
    s_dates = [c for c in scol if c["expiry"]]
    c_dates = [c for c in ccol if c["expiry"]]

    def item(s, comp, name, col, iso):
        days = (date.fromisoformat(iso) - today).days if iso else None
        out.append({
            "server_id": s["id"], "hostname": s["values"].get("hostname", ""),
            "name": name, "version": comp.get("version", ""), "type": comp.get("type", ""),
            "date_kind": col["label"], "date": iso or "", "days": days,
            "status": status_of(days), "server": s["values"], "component": comp,
        })

    for s in data["servers"]:
        for col in s_dates:
            if s["values"].get(col["id"]):
                item(s, {}, "(server)", col, s["values"][col["id"]])
        for comp in s["components"]:
            v = comp["values"]
            for col in c_dates:
                iso = v.get(col["id"])
                if iso or col["id"] == "end_of_support":
                    item(s, v, v.get("name", ""), col, iso)
    out.sort(key=lambda i: (i["date"] or "9999", i["hostname"].casefold(), i["name"].casefold()))
    return out


def in_window(i, window, start, end):
    d = i["days"]
    if window == "all":
        return True
    if window == "nodate":
        return d is None
    if d is None:
        return False
    if window == "expired":
        return d < 0
    if window == "91-180":
        return 90 < d <= 180
    if window == "later":
        return d > 180
    if window == "custom":
        return (not start or i["date"] >= start) and (not end or i["date"] <= end)
    return 0 <= d <= int(window)


def build(data, args, today):
    """`args` is the request's query (a MultiDict). Used by the page and the extracts."""
    window = args.get("window", "all")
    if window not in WINDOWS:
        raise Problem("Unknown expiry window.")
    start, end = args.get("from", ""), args.get("to", "")
    for d in (start, end):
        if d:
            try:
                date.fromisoformat(d)
            except ValueError:
                raise Problem("Dates must look like 2027-01-31.")
    if window == "custom" and start and end and start > end:
        raise Problem("The start of the range is after its end.")
    q = args.get("q", "").strip().casefold()
    retired = args.get("retired") == "1"

    filters, choices = [], []
    items = all_items(data, today)
    if not retired:
        items = [i for i in items if i["server"].get("status") != "Decommissioned"]
    for table in ("server", "component"):
        for c in data["columns"][table]:
            if c["filter"]:
                key = f"{table}.{c['id']}"
                values = sorted({i[table].get(c["id"], "") for i in items} - {""}, key=str.casefold)
                chosen = args.getlist(key)
                choices.append({"key": key, "label": c["label"], "values": values})
                if chosen:
                    filters.append((table, c["id"], set(chosen), c["label"]))

    def matches(i):
        if any(i[t].get(id, "") not in chosen for t, id, chosen, _ in filters):
            return False
        if q:
            hay = [i["date_kind"], i["name"], *i["server"].values(), *i["component"].values()]
            return any(q in str(v).casefold() for v in hay)
        return True

    base = [i for i in items if matches(i)]
    rows = [i for i in base if in_window(i, window, start, end)]
    counts = {k: 0 for k in STATUS}
    for i in base:
        counts[i["status"]] += 1

    said = []
    names = {"expired": "Expired", "91-180": "91 to 180 days", "later": "Over 180 days",
             "nodate": "No date recorded"}
    if window == "custom":
        said.append(f"Expiry from {start or 'any'} to {end or 'any'}")
    elif window != "all":
        said.append(f"Expiry: {names.get(window, f'next {window} days')}")
    said += [f"{label}: {', '.join(sorted(ch))}" for _, _, ch, label in filters]
    if q:
        said.append(f"Search: {args.get('q').strip()}")
    said.append("Decommissioned servers included" if retired else "Decommissioned servers left out")

    servers = [s for s in data["servers"]
               if retired or s["values"].get("status") != "Decommissioned"]
    return {"today": today.isoformat(), "items": rows, "counts": counts, "choices": choices,
            "server_total": len(servers), "server_shown": len({i["server_id"] for i in rows}),
            "applied": said}


# ---- extracts -----------------------------------------------------------
def report_table(data, items):
    """Fixed report columns first, then every other column the team has defined."""
    fixed = ["Hostname", data_label(data, "name"), data_label(data, "version"), "Date type",
             "Expiry date", "Days left", "Status"]
    extra = [("component", c) for c in data["columns"]["component"]
             if c["id"] not in ("name", "version") and not c["expiry"]]
    extra += [("server", c) for c in data["columns"]["server"]
              if c["id"] != "hostname" and not c["expiry"]]
    head = fixed + [("Server: " if t == "server" else "") + c["label"] for t, c in extra]
    rows = []
    for i in items:
        rows.append([i["hostname"], i["name"], i["version"], i["date_kind"], as_date(i["date"]),
                     i["days"], STATUS[i["status"]]]
                    + [typed(c, i[t].get(c["id"], "")) for t, c in extra])
    return head, rows


def data_label(data, id):
    return next(c["label"] for c in data["columns"]["component"] if c["id"] == id)


def as_date(iso):
    return date.fromisoformat(iso) if iso else None


def typed(col, value):
    if not value:
        return None
    if col["type"] == "date":
        return date.fromisoformat(value)
    if col["type"] == "number":
        return float(value) if "." in value else int(value)
    return value


def servers_table(data):
    cols = data["columns"]["server"]
    return ([c["label"] for c in cols] + ["Components"],
            [[typed(c, s["values"].get(c["id"], "")) for c in cols] + [len(s["components"])]
             for s in data["servers"]])


def components_table(data):
    cols = data["columns"]["component"]
    return (["Hostname"] + [c["label"] for c in cols],
            [[s["values"]["hostname"]] + [typed(c, k["values"].get(c["id"], "")) for c in cols]
             for s in data["servers"] for k in s["components"]])


def to_csv(head, rows):
    def safe(v):
        if v is None:
            return ""
        # Excel runs text that starts with these as a formula, so mark it as text.
        if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
            return "'" + v
        return v
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([safe(h) for h in head])
    w.writerows([[safe(v) for v in r] for r in rows])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM: Excel then reads accents right


def to_xlsx(sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for title, head, rows in sheets:
        ws = wb.create_sheet(title)
        for r, row in enumerate([head] + rows, 1):
            for c, v in enumerate(row, 1):
                if v is None:
                    continue
                cell = ws.cell(r, c)
                if isinstance(v, str):
                    v = "".join(ch for ch in v if ch >= " " or ch in "\n\t")
                    cell.value = v
                    cell.data_type = "s"  # never a formula
                else:
                    cell.value = v
                    if isinstance(v, date):
                        cell.number_format = "yyyy-mm-dd"
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A4D")
        for c in range(1, len(head) + 1):
            longest = max([len(str(head[c - 1]))] + [len(str(r[c - 1])) for r in rows[:500]
                                                    if r[c - 1] is not None])
            ws.column_dimensions[get_column_letter(c)].width = min(50, longest + 3)
        ws.freeze_panes = "A2"
        if head and rows:
            ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


