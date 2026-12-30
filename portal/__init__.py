"""DVX Server Inventory: the web application."""
import copy
import json
import secrets
from datetime import timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, Response, g, jsonify, redirect, render_template, request, session,
                   url_for)

from . import importer, report
from .store import Problem, Store, today
from .users import ROLES, Users, check_password_hash

EDIT = ("admin", "editor")
ANY = ("admin", "editor", "viewer")


def _secret(folder):
    path = Path(folder) / "secret.key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        try:
            path.chmod(0o600)
        except OSError:
            pass
    return path.read_text().strip()


def create_app(folder, https=False):
    app = Flask(__name__)
    store, users = Store(folder), Users(folder)
    app.extensions["store"], app.extensions["users"] = store, users
    app.config.update(
        SECRET_KEY=_secret(folder), SESSION_COOKIE_NAME="dvx_inventory",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=https, PERMANENT_SESSION_LIFETIME=timedelta(hours=10),
        MAX_CONTENT_LENGTH=2 * 1024 * 1024)

    # ---- every request ---------------------------------------------------
    @app.before_request
    def who():
        g.user = g.role = None
        name = session.get("user")
        account = users.get(name) if name else None
        if account and account["stamp"] == session.get("stamp"):
            g.user, g.role, g.must_change = name, account["role"], account["must_change"]
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            sent = request.headers.get("X-CSRF") or request.form.get("csrf") or ""
            if not secrets.compare_digest(sent.encode(), session["csrf"].encode()):
                raise Problem("This page is out of date. Reload it and try again.", 403)

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; object-src 'none'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "same-origin"
        if request.endpoint != "static":
            r.headers["Cache-Control"] = "no-store"
        return r

    @app.errorhandler(Problem)
    def problem(e):
        if request.path.startswith("/api/"):
            return jsonify(error=str(e)), e.status
        return render_template("message.html", text=str(e)), e.status

    @app.errorhandler(404)
    def missing(e):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found."), 404
        return render_template("message.html", text="That page does not exist."), 404

    @app.errorhandler(413)
    def too_large(e):
        return jsonify(error="That is too large to send. An import file can be up to 20 MB."), 413

    @app.errorhandler(500)
    def broken(e):
        text = "The server hit an error. The details are in its window or service log."
        if request.path.startswith("/api/"):
            return jsonify(error=text), 500
        return render_template("message.html", text=text), 500

    @app.context_processor
    def common():
        return {"user": g.get("user"), "role": g.get("role"), "roles": ROLES,
                "csrf": session.get("csrf", ""), "can_edit": g.get("role") in EDIT}

    def allow(*roles):
        def wrap(fn):
            @wraps(fn)
            def inner(*a, **kw):
                api = request.path.startswith("/api/")
                if not g.user:
                    if api:
                        raise Problem("You are signed out. Reload the page to sign in.", 401)
                    return redirect(url_for("login"))
                if g.must_change:
                    if api:
                        raise Problem("Change your password first.", 403)
                    return redirect(url_for("password"))
                if g.role not in roles:
                    raise Problem("Your account does not have access to this.", 403)
                return fn(*a, **kw)
            return inner
        return wrap

    def body():
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            raise Problem("The request was not understood.")
        return b

    # ---- signing in -------------------------------------------------------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        error, status = None, 200
        if request.method == "POST":
            try:
                name, account = users.sign_in(request.form.get("username"),
                                              request.form.get("password"), request.remote_addr)
                session.clear()
                session.permanent = True
                session.update(user=name, stamp=account["stamp"], csrf=secrets.token_hex(16))
                return redirect(url_for("home"))
            except Problem as e:
                error, status = str(e), e.status
        return render_template("login.html", error=error), status

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/password", methods=["GET", "POST"])
    def password():
        if not g.user:
            return redirect(url_for("login"))
        error = None
        if request.method == "POST":
            f = request.form
            try:
                if not check_password_hash(users.get(g.user)["hash"], f.get("current", "")):
                    raise Problem("The current password is wrong.")
                if f.get("new") != f.get("again"):
                    raise Problem("The two new passwords are different.")
                if f.get("new") == f.get("current"):
                    raise Problem("Choose a password you are not using now.")
                users.set_password(g.user, f.get("new"), False)
                session["stamp"] = users.get(g.user)["stamp"]
                return redirect(url_for("home"))
            except Problem as e:
                error = str(e)
        return render_template("password.html", error=error, forced=g.must_change)

    # ---- pages --------------------------------------------------------------
    @app.get("/")
    @allow(*ANY)
    def home():
        return redirect(url_for("servers_page" if g.role in EDIT else "report_page"))

    @app.get("/servers")
    @allow(*ANY)
    def servers_page():
        return render_template("servers.html")

    @app.get("/columns")
    @allow(*EDIT)
    def columns_page():
        return render_template("columns.html")

    @app.get("/import")
    @allow(*EDIT)
    def import_page():
        return render_template("import.html")

    @app.get("/report")
    @allow(*ANY)
    def report_page():
        return render_template("report.html")

    @app.get("/users")
    @allow("admin")
    def users_page():
        return render_template("users.html")

    # ---- inventory API ---------------------------------------------------------
    @app.get("/api/inventory")
    @allow(*ANY)
    def inventory():
        d = store.read()
        return jsonify(columns=d["columns"], servers=d["servers"], today=today().isoformat())

    @app.post("/api/servers")
    @allow(*EDIT)
    def server_add():
        return jsonify(store.add_server(g.user, body().get("values")))

    @app.put("/api/servers/<sid>")
    @allow(*EDIT)
    def server_edit(sid):
        b = body()
        return jsonify(store.update_server(g.user, sid, b.get("values"), b.get("rev")))

    @app.delete("/api/servers/<sid>")
    @allow(*EDIT)
    def server_delete(sid):
        store.delete_server(g.user, sid)
        return jsonify(ok=True)

    @app.post("/api/servers/<sid>/components")
    @allow(*EDIT)
    def component_add(sid):
        return jsonify(store.add_component(g.user, sid, body().get("values")))

    @app.put("/api/servers/<sid>/components/<cid>")
    @allow(*EDIT)
    def component_edit(sid, cid):
        b = body()
        return jsonify(store.update_component(g.user, sid, cid, b.get("values"), b.get("rev")))

    @app.delete("/api/servers/<sid>/components/<cid>")
    @allow(*EDIT)
    def component_delete(sid, cid):
        store.delete_component(g.user, sid, cid)
        return jsonify(ok=True)

    @app.post("/api/columns/<table>")
    @allow(*EDIT)
    def column_add(table):
        return jsonify(store.add_column(g.user, table, body()))

    @app.put("/api/columns/<table>/<cid>")
    @allow(*EDIT)
    def column_edit(table, cid):
        return jsonify(store.update_column(g.user, table, cid, body()))

    @app.delete("/api/columns/<table>/<cid>")
    @allow(*EDIT)
    def column_delete(table, cid):
        store.delete_column(g.user, table, cid)
        return jsonify(ok=True)

    @app.post("/api/columns/<table>/<cid>/move")
    @allow(*EDIT)
    def column_move(table, cid):
        store.move_column(g.user, table, cid, 1 if body().get("step") == 1 else -1)
        return jsonify(ok=True)

    # ---- CSV import: the browser sends the file at each step, so nothing is kept in between ----
    def import_request():
        request.max_content_length = request.max_form_memory_size = importer.MAX_BYTES + 4 * 1024 * 1024
        file = request.files.get("file")
        try:
            options = json.loads(request.form.get("options") or "{}")
        except ValueError:
            options = None
        if file is None or not isinstance(options, dict):
            raise Problem("Choose a CSV file.")
        return file.read(), options

    @app.post("/api/import/read")
    @allow(*EDIT)
    def import_read():
        raw, options = import_request()
        return jsonify(importer.look(store.read(), raw, options.get("header_row")))

    @app.post("/api/import/preview")
    @allow(*EDIT)
    def import_preview():
        raw, options = import_request()
        data = copy.deepcopy(store.read())
        stamp = importer.fingerprint(data)
        plan = importer.build(data, raw, options)
        return jsonify(stamp=stamp, **importer.preview(plan, data))

    @app.post("/api/import/save")
    @allow(*EDIT)
    def import_save():
        raw, options = import_request()

        def run(data):
            if importer.fingerprint(data) != options.get("stamp"):
                raise Problem("Someone changed the inventory after this preview was made. "
                              "Check the file again to see an up-to-date preview.", 409)
            plan = importer.build(data, raw, options)
            return importer.apply(data, plan, options.get("decisions") or {}, str(options.get("name") or "")[:200])
        return jsonify(store.import_csv(g.user, run))

    # ---- accounts API -----------------------------------------------------------
    @app.get("/api/users")
    @allow("admin")
    def user_list():
        return jsonify(me=g.user, roles=ROLES, users=[
            {"name": n, "role": u["role"], "must_change": u["must_change"]}
            for n, u in sorted(users.all().items())])

    @app.post("/api/users")
    @allow("admin")
    def user_add():
        b = body()
        return jsonify(name=users.create(str(b.get("name") or ""), b.get("role"),
                                         str(b.get("password") or "")))

    @app.put("/api/users/<name>")
    @allow("admin")
    def user_edit(name):
        b = body()
        if b.get("role"):
            users.set_role(name, b["role"])
        if b.get("password"):
            users.set_password(name, str(b["password"]), name != g.user)
            if name == g.user:
                session["stamp"] = users.get(name)["stamp"]
        return jsonify(ok=True)

    @app.delete("/api/users/<name>")
    @allow("admin")
    def user_delete(name):
        if name == g.user:
            raise Problem("You can't delete the account you are signed in with.")
        users.delete(name)
        return jsonify(ok=True)

    # ---- report and extracts ------------------------------------------------------
    @app.get("/api/report")
    @allow(*ANY)
    def report_data():
        d = store.read()
        r = report.build(d, request.args, today())
        r["columns"] = d["columns"]
        return jsonify(r)

    def download(content, name, ext):
        kind = {"csv": "text/csv; charset=utf-8",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[ext]
        return Response(content, mimetype=kind, headers={
            "Content-Disposition": f'attachment; filename="{name}-{today().isoformat()}.{ext}"'})

    @app.get("/export/report.<any(csv, xlsx):ext>")
    @allow(*ANY)
    def export_report(ext):
        d = store.read()
        r = report.build(d, request.args, today())
        head, rows = report.report_table(d, r["items"])
        if ext == "csv":
            return download(report.to_csv(head, rows), "expiry-report", ext)
        shown = {k: sum(i["status"] == k for i in r["items"]) for k in report.STATUS}
        summary = [[label, shown[k]] for k, label in report.STATUS.items()]
        summary += [["Total items", len(rows)], ["Servers with these items", r["server_shown"]],
                    ["Report date", today()]] + [["Filter", s] for s in r["applied"]]
        return download(report.to_xlsx([("Summary", ["Measure", "Value"], summary),
                                        ("Expiry report", head, rows)]), "expiry-report", ext)

    @app.get("/export/inventory.xlsx")
    @allow(*ANY)
    def export_inventory():
        d = store.read()
        return download(report.to_xlsx([("Servers", *report.servers_table(d)),
                                        ("Components", *report.components_table(d))]),
                        "server-inventory", "xlsx")

    @app.get("/export/<any(servers, components):what>.csv")
    @allow(*ANY)
    def export_csv(what):
        d = store.read()
        table = report.servers_table(d) if what == "servers" else report.components_table(d)
        return download(report.to_csv(*table), what, "csv")

    return app
