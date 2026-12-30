"""Flat-file storage: everything lives in one JSON file, written atomically."""
import copy
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import date, datetime
from pathlib import Path

TYPES = ("text", "number", "date", "choice")
MAX_TEXT = 2000
BACKUPS_KEPT = 60


class Problem(Exception):
    """A mistake the user can fix. `status` is the HTTP status to answer with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _col(id, label, type="text", **kw):
    base = {"id": id, "label": label, "type": type, "options": [], "required": False,
            "filter": False, "expiry": False, "builtin": False}
    base.update(kw)
    return base


def default_data():
    return {
        "format": 1,
        "columns": {
            "server": [
                _col("hostname", "Hostname", required=True, builtin=True),
                _col("ip_address", "IP address"),
                _col("environment", "Environment", "choice", filter=True,
                     options=["Production", "UAT", "Development", "DR"]),
                _col("location", "Location", filter=True),
                _col("owner", "Owner team", filter=True),
                _col("status", "Status", "choice", filter=True, builtin=True,
                     options=["Active", "Standby", "Decommissioned"]),
                _col("warranty_end", "Hardware warranty end", "date", expiry=True),
                _col("notes", "Notes"),
            ],
            "component": [
                _col("name", "Application / component", required=True, builtin=True),
                _col("type", "Type", "choice", filter=True, builtin=True,
                     options=["Operating system", "Application", "Database",
                              "Middleware", "Runtime", "Security agent", "Other"]),
                _col("version", "Version", builtin=True),
                _col("vendor", "Vendor", filter=True),
                _col("end_of_support", "End of support", "date", expiry=True, builtin=True),
                _col("notes", "Notes"),
            ],
        },
        "servers": [],
    }


def write_atomic(path, text):
    """Write beside the target then swap, so a crash never leaves half a file."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a scanner or editor holds the file briefly
            if attempt == 9:
                raise
            time.sleep(0.1)


class JsonFile:
    """A JSON document with a lock and a cache that notices outside edits."""

    def __init__(self, path, default):
        self.path = Path(path)
        self.default = default
        self.lock = threading.RLock()
        self._cache = None
        self._stamp = None

    def _load(self):
        if not self.path.exists():
            self._cache, self._stamp = self.default(), None
            return self._cache
        st = self.path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if self._cache is None or stamp != self._stamp:
            with open(self.path, encoding="utf-8") as f:
                self._cache = json.load(f)
            self._stamp = stamp
        return self._cache

    def read(self):
        """Current data. Callers must not change what they get back."""
        with self.lock:
            return self._load()

    def save(self, data):
        with self.lock:
            write_atomic(self.path, json.dumps(data, indent=1, ensure_ascii=False))
            st = self.path.stat()
            self._cache, self._stamp = data, (st.st_mtime_ns, st.st_size)


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.file = JsonFile(self.folder / "inventory.json", default_data)
        self.backups = self.folder / "backups"

    # ---- plumbing -------------------------------------------------------
    def read(self):
        return self.file.read()

    def _change(self, user, action, fn):
        with self.file.lock:
            data = copy.deepcopy(self.file.read())
            result, detail = fn(data)
            self._backup()
            self.file.save(data)
            self._log(user, action, detail)
            return result

    def _backup(self):
        """Keep the state from before the first change in each hour."""
        if not self.file.path.exists():
            return
        self.backups.mkdir(exist_ok=True)
        target = self.backups / f"inventory-{datetime.now():%Y%m%d-%H}00.json"
        if not target.exists():
            shutil.copy2(self.file.path, target)
            for old in sorted(self.backups.glob("inventory-*.json"))[:-BACKUPS_KEPT]:
                old.unlink()

    def _log(self, user, action, detail):
        line = {"time": datetime.now().isoformat(timespec="seconds"),
                "user": user, "action": action, "detail": detail}
        with open(self.folder / "changes.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    # ---- values ---------------------------------------------------------
    @staticmethod
    def _clean(columns, incoming):
        if not isinstance(incoming, dict):
            raise Problem("The entry is not in the expected form.")
        out = {}
        for c in columns:
            raw = incoming.get(c["id"], "")
            value = "" if raw is None else str(raw).strip()
            if not value:
                if c["required"]:
                    raise Problem(f"{c['label']} is required.")
                continue
            if len(value) > MAX_TEXT:
                raise Problem(f"{c['label']} is longer than {MAX_TEXT} characters.")
            if c["type"] == "date":
                try:
                    value = datetime.strptime(value, "%Y-%m-%d").date().isoformat()
                except ValueError:
                    raise Problem(f"{c['label']} must be a date, such as 2027-01-31.")
            elif c["type"] == "number":
                if not re.fullmatch(r"-?\d+(\.\d+)?", value):
                    raise Problem(f"{c['label']} must be a number.")
            elif c["type"] == "choice" and value not in c["options"]:
                raise Problem(f"{c['label']} must be one of: {', '.join(c['options'])}.")
            out[c["id"]] = value
        return out

    @staticmethod
    def _find(items, id, what):
        for item in items:
            if item["id"] == id:
                return item
        raise Problem(f"That {what} no longer exists. Someone may have deleted it.", 404)

    @staticmethod
    def _check_rev(item, rev):
        if item["rev"] != rev:
            raise Problem("Someone else changed this entry while you had it open. "
                          "Close it, check the new values, then make your change again.", 409)

    # ---- servers --------------------------------------------------------
    @staticmethod
    def _unique_host(data, values, skip=None):
        host = values["hostname"].casefold()
        for s in data["servers"]:
            if s["id"] != skip and s["values"].get("hostname", "").casefold() == host:
                raise Problem(f"A server named {values['hostname']} already exists.")

    def add_server(self, user, values):
        def fn(data):
            v = self._clean(data["columns"]["server"], values)
            self._unique_host(data, v)
            s = {"id": uuid.uuid4().hex, "rev": 1, "values": v, "components": []}
            data["servers"].append(s)
            return s, {"hostname": v["hostname"], "values": v}
        return self._change(user, "add server", fn)

    def update_server(self, user, id, values, rev):
        def fn(data):
            s = self._find(data["servers"], id, "server")
            self._check_rev(s, rev)
            v = self._clean(data["columns"]["server"], values)
            self._unique_host(data, v, id)
            before, s["values"] = s["values"], v
            s["rev"] += 1
            return s, {"hostname": v["hostname"], "before": before, "after": v}
        return self._change(user, "edit server", fn)

    def delete_server(self, user, id):
        def fn(data):
            s = self._find(data["servers"], id, "server")
            data["servers"].remove(s)
            return None, {"hostname": s["values"]["hostname"], "deleted": s}
        return self._change(user, "delete server", fn)

    # ---- components -----------------------------------------------------
    def add_component(self, user, sid, values):
        def fn(data):
            s = self._find(data["servers"], sid, "server")
            v = self._clean(data["columns"]["component"], values)
            c = {"id": uuid.uuid4().hex, "rev": 1, "values": v}
            s["components"].append(c)
            return c, {"hostname": s["values"]["hostname"], "values": v}
        return self._change(user, "add component", fn)

    def update_component(self, user, sid, cid, values, rev):
        def fn(data):
            s = self._find(data["servers"], sid, "server")
            c = self._find(s["components"], cid, "component")
            self._check_rev(c, rev)
            before = c["values"]
            c["values"] = self._clean(data["columns"]["component"], values)
            c["rev"] += 1
            return c, {"hostname": s["values"]["hostname"], "before": before, "after": c["values"]}
        return self._change(user, "edit component", fn)

    def delete_component(self, user, sid, cid):
        def fn(data):
            s = self._find(data["servers"], sid, "server")
            c = self._find(s["components"], cid, "component")
            s["components"].remove(c)
            return None, {"hostname": s["values"]["hostname"], "deleted": c}
        return self._change(user, "delete component", fn)

    def import_csv(self, user, fn):
        """Save a whole import as one change, with a copy of the inventory from just before it."""
        def run(data):
            result = fn(data)
            self._snapshot("before-import")
            return result
        return self._change(user, "import csv", run)

    # ---- columns --------------------------------------------------------
    @staticmethod
    def _table(data, table):
        if table not in data["columns"]:
            raise Problem("Unknown table.", 404)
        return data["columns"][table]

    @staticmethod
    def _rows(data, table):
        if table == "server":
            return [s["values"] for s in data["servers"]]
        return [c["values"] for s in data["servers"] for c in s["components"]]

    @staticmethod
    def _column_fields(cols, body, type, skip=None):
        label = str(body.get("label") or "").strip()
        if not label or len(label) > 60:
            raise Problem("Give the column a name of up to 60 characters.")
        if any(c["id"] != skip and c["label"].casefold() == label.casefold() for c in cols):
            raise Problem(f"There is already a column named {label}.")
        options = []
        if type == "choice":
            raw = body.get("options") or []
            if not isinstance(raw, list):
                raise Problem("The choices are not in the expected form.")
            for o in raw:
                o = str(o).strip()
                if o and o not in options:
                    options.append(o)
            if not options:
                raise Problem("Add at least one choice.")
        return {"label": label, "options": options, "required": bool(body.get("required")),
                "filter": bool(body.get("filter")) and type in ("text", "choice"),
                "expiry": bool(body.get("expiry")) and type == "date"}

    def add_column(self, user, table, body):
        def fn(data):
            cols = self._table(data, table)
            type = body.get("type")
            if type not in TYPES:
                raise Problem("Choose a column type.")
            fields = self._column_fields(cols, body, type)
            if fields["required"] and self._rows(data, table):
                raise Problem("Existing entries would have no value for a required column. "
                              "Add it as optional, fill it in, then make it required.")
            c = _col("c_" + uuid.uuid4().hex[:8], "", type)
            c.update(fields)
            cols.append(c)
            return c, {"table": table, "column": c}
        return self._change(user, "add column", fn)

    def update_column(self, user, table, id, body):
        def fn(data):
            cols = self._table(data, table)
            c = self._find(cols, id, "column")
            fields = self._column_fields(cols, body, c["type"], id)
            rows = self._rows(data, table)
            if c["builtin"]:  # the report depends on these staying as they are
                fields["required"] = c["required"]
                fields["expiry"] = c["expiry"]
                if id == "status" and "Decommissioned" not in fields["options"]:
                    raise Problem("Keep the Decommissioned choice. The report uses it to "
                                  "leave out retired servers.")
            if fields["required"] and not c["required"]:
                empty = sum(1 for r in rows if not r.get(id))
                if empty:
                    raise Problem(f"{empty} existing entries have no value in this column. "
                                  "Fill them in before making it required.")
            if c["type"] == "choice":
                used = {r[id] for r in rows if r.get(id)} - set(fields["options"])
                if used:
                    raise Problem(f"Still in use, so it can't be removed: {', '.join(sorted(used))}.")
            before = dict(c)
            c.update(fields)
            return c, {"table": table, "before": before, "after": c}
        return self._change(user, "edit column", fn)

    def delete_column(self, user, table, id):
        def fn(data):
            cols = self._table(data, table)
            c = self._find(cols, id, "column")
            if c["builtin"]:
                raise Problem(f"{c['label']} is built in and can't be deleted. You can rename it.")
            cols.remove(c)
            lost = [r.pop(id) for r in self._rows(data, table) if id in r]
            # Forms opened before the deletion must not overwrite with stale values.
            return None, {"table": table, "column": c, "values_removed": len(lost)}
        with self.file.lock:
            self._snapshot("before-column-delete")
            return self._change(user, "delete column", fn)

    def _snapshot(self, why):
        if self.file.path.exists():
            self.backups.mkdir(exist_ok=True)
            shutil.copy2(self.file.path, self.backups / f"{why}-{datetime.now():%Y%m%d-%H%M%S}.json")

    def list_backups(self):
        """Names of the copies, oldest first."""
        return [p.name for p in sorted(self.backups.glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name))]

    def restore(self, name):
        if name not in self.list_backups():
            raise Problem(f"There is no backup called {name}.")
        with self.file.lock:
            data = json.loads((self.backups / name).read_text(encoding="utf-8"))
            self._snapshot("before-restore")
            self.file.save(data)
            self._log("command line", "restore backup", {"backup": name})

    def move_column(self, user, table, id, step):
        def fn(data):
            cols = self._table(data, table)
            c = self._find(cols, id, "column")
            i = cols.index(c)
            j = max(0, min(len(cols) - 1, i + (1 if step > 0 else -1)))
            cols.insert(j, cols.pop(i))
            return None, {"table": table, "column": c["label"], "position": j + 1}
        return self._change(user, "move column", fn)


def today():
    return date.today()
