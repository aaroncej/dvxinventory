import io
import re
from datetime import date

import pytest
from openpyxl import load_workbook

import portal
from portal import create_app

TODAY = date(2026, 12, 30)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(portal, "today", lambda: TODAY)
    app = create_app(tmp_path)
    for n, r in (("boss", "admin"), ("ed", "editor"), ("vi", "viewer")):
        app.extensions["users"].create(n, r, "long-password", False)
    return app


class Browser:
    def __init__(self, app, name=None, password="long-password"):
        self.c = app.test_client()
        self.token()
        if name:
            self.login = self.c.post("/login", data={"username": name, "password": password, "csrf": self.csrf})
            self.token()

    def token(self):
        html = self.c.get("/login").get_data(as_text=True)
        self.csrf = re.search(r'name="csrf" content="(\w+)"', html)[1]

    def __call__(self, method, url, **body):
        return self.c.open(url, method=method, json=body or None, headers={"X-CSRF": self.csrf})


@pytest.fixture
def ed(app):
    return Browser(app, "ed")


def add(b, host="web1", comps=(), **v):
    s = b("POST", "/api/servers", values={"hostname": host, **v}).json
    for name, eos in comps:
        r = b("POST", f"/api/servers/{s['id']}/components", values={"name": name, "end_of_support": eos, "version": "1"})
        assert r.status_code == 200, r.json
    return s


def test_server_and_component_lifecycle(ed):
    s = add(ed, comps=[("SQL", "2027-01-05")])
    assert ed("POST", "/api/servers", values={"hostname": "WEB1"}).status_code == 400
    ok = ed("PUT", f"/api/servers/{s['id']}", values={"hostname": "web2"}, rev=1)
    assert ok.json["rev"] == 2
    assert ed("PUT", f"/api/servers/{s['id']}", values={"hostname": "x"}, rev=1).status_code == 409
    c = ed("GET", "/api/inventory").json["servers"][0]["components"][0]
    url = f"/api/servers/{s['id']}/components/{c['id']}"
    assert ed("PUT", url, values={"name": "SQL", "end_of_support": "soon"}, rev=1).status_code == 400
    assert ed("PUT", url, values={"name": "SQL 2"}, rev=1).status_code == 200
    assert ed("DELETE", url).status_code == 200
    assert ed("DELETE", f"/api/servers/{s['id']}").status_code == 200
    assert ed("GET", "/api/inventory").json["servers"] == []


def test_columns(ed, tmp_path):
    col = ed("POST", "/api/columns/server", label="Rack", type="choice", options=["A", "B"]).json
    s = add(ed, **{col["id"]: "A"})
    assert ed("POST", "/api/servers", values={"hostname": "b", col["id"]: "Z"}).status_code == 400
    url = f"/api/columns/server/{col['id']}"
    assert ed("PUT", url, label="Rack", options=["B"]).status_code == 400  # A is in use
    assert ed("PUT", url, label="Rack row", options=["A", "C"]).json["label"] == "Rack row"
    assert ed("POST", "/api/columns/server", label="rack ROW", type="text").status_code == 400
    assert ed("POST", "/api/columns/server", label="Need", type="text", required=True).status_code == 400
    assert ed("DELETE", url).status_code == 200
    assert col["id"] not in ed("GET", "/api/inventory").json["servers"][0]["values"]
    assert list(tmp_path.glob("backups/before-column-delete-*"))
    assert ed("DELETE", "/api/columns/component/end_of_support").status_code == 400
    assert ed("PUT", "/api/columns/server/status", label="Status", options=["Active"]).status_code == 400


def test_roles_and_csrf(app, ed):
    vi, anon = Browser(app, "vi"), Browser(app)
    assert vi("POST", "/api/servers", values={"hostname": "x"}).status_code == 403
    for url in ("/columns", "/users", "/api/users"):
        assert vi("GET", url).status_code == 403
    assert ed("GET", "/api/users").status_code == 403
    assert vi("GET", "/api/report").status_code == vi("GET", "/export/inventory.xlsx").status_code == 200
    assert anon("GET", "/api/inventory").status_code == 401
    assert anon("GET", "/export/report.csv").status_code == 302
    ed.csrf = "wrong"
    assert ed("POST", "/api/servers", values={"hostname": "x"}).status_code == 403


def test_accounts(app):
    boss = Browser(app, "boss")
    assert boss("DELETE", "/api/users/boss").status_code == 400
    assert boss("PUT", "/api/users/boss", role="viewer").status_code == 400
    boss("POST", "/api/users", name="New", role="viewer", password="temporary-1")
    new = Browser(app, "new", "temporary-1")
    assert new("GET", "/api/report").status_code == 403  # must change password first
    vi = Browser(app, "vi")
    boss("PUT", "/api/users/vi", password="another-long-one")
    assert vi("GET", "/api/report").status_code == 401  # old session ended
    codes = [Browser(app, "ed", "nope").login.status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_report_boundaries(ed):
    add(ed, "a", [("past", "2026-12-29"), ("today", "2026-12-30"), ("d90", "2027-03-30"), ("d91", "2027-03-31"),
                  ("d180", "2027-06-28"), ("d181", "2027-06-29"), ("none", "")], warranty_end="2027-01-10")
    add(ed, "old", [("gone", "2026-01-01")], status="Decommissioned")
    get = lambda q: ed("GET", "/api/report?" + q).json
    assert get("")["counts"] == {"expired": 1, "soon": 3, "next": 2, "later": 1, "nodate": 1}
    names = lambda q: [i["name"] for i in get(q)["items"]]
    assert names("window=expired") == ["past"]
    assert names("window=expired&retired=1") == ["gone", "past"]
    assert names("window=90") == ["today", "(server)", "d90"]
    assert names("window=91-180") == ["d91", "d180"]
    assert names("window=custom&from=2027-03-31&to=2027-03-31") == ["d91"]
    assert names("window=nodate") == ["none"]
    assert names("q=D18") == ["d180", "d181"]
    assert ed("GET", "/api/report?window=custom&from=2028-01-01&to=2027-01-01").status_code == 400


def test_filters_and_extracts_agree(ed):
    add(ed, "p", [("=1+1", "2027-01-05")], environment="Production")
    add(ed, "u", [("x", "2027-01-05")], environment="UAT")
    q = "server.environment=Production"
    assert [i["hostname"] for i in ed("GET", "/api/report?" + q).json["items"]] == ["p"]
    text = ed("GET", "/export/report.csv?" + q).get_data(as_text=True)
    assert "'=1+1" in text and "\nu," not in text
    wb = load_workbook(io.BytesIO(ed("GET", "/export/report.xlsx?" + q).data))
    ws = wb["Expiry report"]
    assert ws.max_row == 2 and ws["B2"].value == "=1+1" and ws["B2"].data_type == "s"
    assert ws["E2"].value.date() == date(2027, 1, 5)
    wb = load_workbook(io.BytesIO(ed("GET", "/export/inventory.xlsx").data))
    assert wb["Servers"].max_row == 3 and wb["Components"].max_row == 3


def test_restore_backup(app, ed, monkeypatch, capsys):
    import app as cli
    store = app.extensions["store"]
    add(ed, "keep")
    store._snapshot("before-import")
    add(ed, "extra")
    name = next(n for n in store.list_backups() if n.startswith("before-import"))
    monkeypatch.setenv("DATA_FOLDER", str(store.folder))

    def run(*args):
        monkeypatch.setattr("sys.argv", ["app.py", *args])
        cli.main()
        return capsys.readouterr().out

    assert name in run("backups")
    run("restore", name)
    hosts = [s["values"]["hostname"] if "values" in s else s["hostname"] for s in store.read()["servers"]]
    assert hosts == ["keep"]  # the running portal notices the change
    assert any(n.startswith("before-restore") for n in store.list_backups())
    for bad in ("../inventory.json", "nope.json"):
        with pytest.raises(SystemExit):
            run("restore", bad)
