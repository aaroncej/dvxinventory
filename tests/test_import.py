import io
import json

import pytest

from portal.importer import parse, read_date
from tests.test_portal import Browser, add, app, ed  # noqa: F401


def post(b, step, text, **options):
    raw = text if isinstance(text, bytes) else text.encode()
    r = b.c.post(f"/api/import/{step}", headers={"X-CSRF": b.csrf},
                 data={"file": (io.BytesIO(raw), "x.csv"), "options": json.dumps(options)})
    return r


def check(b, text, **options):
    """Preview using the suggested matches."""
    found = post(b, "read", text).json
    options = {"header_row": found["header_row"], "date_order": "dmy", "columns": found["suggested"], **options}
    r = post(b, "preview", text, **options)
    assert r.status_code == 200, r.json
    return r.json, {**options, "stamp": r.json["stamp"]}


def flags(p, kind="component"):
    return [(i["host"], i["name"], i["flag"], i["action"]) for i in p["items"] if i["kind"] == kind]


def stored(b):
    return {s["values"]["hostname"]: s for s in b("GET", "/api/inventory").json["servers"]}


def names(s):
    return [(c["values"]["name"], c["values"].get("version", "")) for c in s["components"]]


LONG = """Hostname,IP,Component,Version,EOL date
web1,10.0.0.1,Docker,24.0,31/01/2027
WEB1,10.0.0.1,Apache,2.4,
web1,10.0.0.1,docker,v24.0,31/01/2027
web1,10.0.0.2,OpenSSL,1.1.1,soon
db1,10.0.0.9,Java,8,
db1,,Java,11,
,,NBU agent,10,
"""


def test_one_row_per_component(ed, tmp_path):
    p, o = check(ed, LONG)
    assert flags(p) == [("web1", "Docker", "new", "add"), ("web1", "Apache", "new", "add"),
                        ("web1", "docker", "file", "skip"), ("web1", "OpenSSL", "new", "add"),
                        ("db1", "Java", "possible", "add"), ("db1", "Java", "possible", "add")]
    web = p["items"][0]
    assert "row 2 has 10.0.0.1 and row 5 has 10.0.0.2" in web["issues"][0]
    assert "soon" in next(i for i in p["items"] if i["name"] == "OpenSSL")["issues"][0]
    assert p["items"][-1]["flag"] == "problem" and p["items"][-1]["row"] == 8
    assert stored(ed) == {}  # a preview saves nothing
    r = post(ed, "save", LONG, **o)
    assert r.json == {"servers_added": 2, "servers_updated": 0, "components_added": 5, "components_updated": 0}
    s = stored(ed)
    assert names(s["web1"]) == [("Docker", "24.0"), ("Apache", "2.4"), ("OpenSSL", "1.1.1")]
    assert s["web1"]["components"][0]["values"]["end_of_support"] == "2027-01-31"
    # the same file again: everything is recognised
    p, o = check(ed, LONG)
    assert {i["flag"] for i in p["items"]} == {"portal", "file", "problem"}
    assert post(ed, "save", LONG, **o).status_code == 400
    p, _ = check(ed, LONG, fill_down=True)
    assert ("db1", "NBU agent", "new", "add") in flags(p)


def test_one_row_per_server(ed):
    text = ("Asset list 2026;;;;;;\nServer Name;OS;OS Version;Docker Version;Docker EOL;BMC agent;NBU agent;Rack\n"
            "app1;RHEL;8.6;Docker 24.0;2027-01-31;Yes;No;A1\napp2;Windows;2019;-;;n/a;10.1;\napp1;RHEL;8.6;25.0;;Yes;;A1\n")
    found = post(ed, "read", text).json
    assert found["header_row"] == 2 and found["suggested"][-1] == {"to": "skip"}
    cols = found["suggested"][:-1] + [{"to": "new:server", "label": "Rack", "type": "text"}]
    p, o = check(ed, text, columns=cols)
    assert ("app1", "", "file", "skip") in flags(p, "server")
    assert flags(p)[:3] == [("app1", "RHEL", "new", "add"), ("app1", "Docker", "possible", "add"), ("app1", "BMC agent", "new", "add")]
    assert flags(p)[3:6] == [("app1", "RHEL", "file", "skip"), ("app1", "Docker", "possible", "add"), ("app1", "BMC agent", "file", "skip")]
    assert "columns" in p and not any(c["label"] == "Rack" for c in ed("GET", "/api/inventory").json["columns"]["server"])
    assert post(ed, "save", text, **o).status_code == 200
    s = stored(ed)
    assert names(s["app2"]) == [("Windows", "2019"), ("NBU agent", "10.1")]
    assert s["app1"]["components"][0]["values"]["type"] == "Operating system"
    rack = next(c["id"] for c in ed("GET", "/api/inventory").json["columns"]["server"] if c["label"] == "Rack")
    assert s["app1"]["values"][rack] == "A1"


def test_against_the_portal(ed, tmp_path):
    add(ed, "web1", [("Docker", "2026-01-01"), ("Apache", "2026-02-02")], owner="Infra")
    text = "hostname,owner,component,version,eos\nWeb1,Web team,Docker,1,2028-01-01\nweb1,,Apache,2.4,\nweb1,,OpenSSL,3,\nweb1.dvx.local,,OpenSSL,3,\n"
    p, o = check(ed, text)
    assert flags(p, "server") == [("Web1", "", "portal", "skip"), ("web1.dvx.local", "", "possible", "add")]
    assert flags(p)[:3] == [("Web1", "Docker", "portal", "skip"), ("Web1", "Apache", "possible", "skip"), ("Web1", "OpenSSL", "new", "add")]
    keys = {i["name"] or i["host"]: i["key"] for i in p["items"] if i["host"] == "Web1"}
    choose = {keys["Web1"]: "update", keys["Docker"]: "update", keys["Apache"]: "update", "s:web1.dvx.local": "skip"}
    assert post(ed, "save", text, **o, decisions={keys["OpenSSL"]: "update"}).status_code == 400
    r = post(ed, "save", text, **o, decisions=choose, name="x.csv")
    assert r.json == {"servers_added": 0, "servers_updated": 1, "components_added": 1, "components_updated": 2}
    s = stored(ed)
    assert list(s) == ["web1"] and s["web1"]["values"]["owner"] == "Web team" and s["web1"]["rev"] == 2
    docker, apache, _ = s["web1"]["components"]
    assert docker["values"]["end_of_support"] == "2028-01-01"
    assert apache["values"] == {"name": "Apache", "version": "2.4"}  # the old version's date is gone
    assert list(tmp_path.glob("backups/before-import-*"))
    assert "import csv" in (tmp_path / "changes.log").read_text()
    # another change after the preview
    p, o = check(ed, "hostname\nnew1\n")
    add(ed, "other")
    assert post(ed, "save", "hostname\nnew1\n", **o).status_code == 409


def test_choices_and_required(ed):
    text = "hostname,environment\na,production\nb,SIT\n"
    p, o = check(ed, text)
    assert p["new_choices"] == [{"label": "Environment", "choices": ["SIT"]}]
    post(ed, "save", text, **o, decisions={"s:b": "skip"})
    env = lambda: next(c for c in ed("GET", "/api/inventory").json["columns"]["server"] if c["id"] == "environment")
    assert "SIT" not in env()["options"] and stored(ed)["a"]["values"]["environment"] == "Production"
    p, o = check(ed, text, add_choices=False)
    assert "SIT" in p["items"][1]["issues"][0]
    assert ed("PUT", "/api/columns/server/environment", label="Environment", options=env()["options"], required=True).status_code == 200
    p, _ = check(ed, "hostname\nc\n")
    assert p["items"][0]["flag"] == "problem"


def test_own_extracts_come_back(ed):
    add(ed, "a", [("=1+1", "2027-01-05"), ("Docker", "")], environment="Production")
    for what in ("components", "servers"):
        p, _ = check(ed, ed("GET", f"/export/{what}.csv").data)
        assert {i["flag"] for i in p["items"]} == {"portal"} and not any("file has" in n for i in p["items"] for n in i["notes"]), p


def test_bad_files_and_access(app, ed):  # noqa: F811
    for raw in (b"", b"PK\x03\x04", b"a\0b", b"hostname\n"):
        r = post(ed, "read", raw)
        assert r.status_code == 400 and r.json["error"]
    two = [{"to": "server:hostname"}, {"to": "server:hostname"}]
    for cols in (two, [{"to": "skip"}] * 2, [{"to": "server:hostname"}], [{"to": "server:hostname"}, {"to": "component:version"}],
                 [{"to": "server:hostname"}, {"to": "new:server", "label": "Owner team", "type": "text"}], None):
        assert post(ed, "preview", "h,i\na,b\n", columns=cols).status_code == 400
    assert post(Browser(app, "vi"), "read", "hostname\na\n").status_code == 403
    assert Browser(app, "vi")("GET", "/import").status_code == 403
    big = "hostname,notes\n" + "".join(f"h{i},{'x' * 100}\n" for i in range(40_000))  # over the usual 2 MB limit
    assert post(ed, "read", big).json["rows"] == 40_000


def test_reading():
    assert parse("sep=;\na;b\n".encode())[1] == ["a", "b"]
    assert parse("a\tb\né\tc\n".encode("utf-16"))[1] == ["é", "c"]
    assert parse("a,b\né,c\n".encode("cp1252"))[1] == ["é", "c"]


@pytest.mark.parametrize("text,order,want", [
    ("03/04/2027", "dmy", "2027-04-03"), ("03/04/2027", "mdy", "2027-03-04"), ("31/01/2027", "mdy", None),
    ("2027-01-31 00:00:00", "dmy", "2027-01-31"), ("31-Jan-27", "dmy", "2027-01-31"), ("Jan 31, 2027", "dmy", "2027-01-31"),
    ("46418", "dmy", "2027-01-31"), ("Jan 2027", "dmy", None), ("30/02/2027", "dmy", None), ("20270131", "dmy", "2027-01-31")])
def test_dates(text, order, want):
    assert read_date(text, order) == want
