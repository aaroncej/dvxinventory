"""Start the portal, or manage it from the command line.

    python app.py                      start the portal
    python app.py --demo               start with sample data, in its own folder
    python app.py reset-password NAME  give an account a new temporary password
    python app.py backups              list the copies of the inventory
    python app.py restore NAME         put one of those copies back

Settings come from the environment: PORT, DATA_FOLDER, HTTPS_CERTIFICATE, HTTPS_KEY.
"""
import argparse
import os
import secrets
import signal
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def stop(*_):
    raise KeyboardInterrupt


def main():
    p = argparse.ArgumentParser(description="DVX Server Inventory portal")
    p.add_argument("command", nargs="?", choices=["run", "reset-password", "backups", "restore"], default="run")
    p.add_argument("name", nargs="?")
    p.add_argument("--demo", action="store_true", help="use sample data in a separate folder")
    p.add_argument("--port", type=int)
    a = p.parse_args()

    from cheroot.wsgi import Server
    from portal import create_app
    from portal.store import Problem

    folder = Path(os.environ.get("DATA_FOLDER") or HERE / "data")
    if a.demo:
        folder = folder / "demo"  # never mixed with the real records
    cert, key = os.environ.get("HTTPS_CERTIFICATE"), os.environ.get("HTTPS_KEY")
    if bool(cert) != bool(key):
        sys.exit("Set both HTTPS_CERTIFICATE and HTTPS_KEY, or neither.")
    app = create_app(folder, https=bool(cert))
    users = app.extensions["users"]

    if a.command == "reset-password":
        if not a.name:
            sys.exit("Give the username, for example: python app.py reset-password admin")
        temp = secrets.token_urlsafe(10)
        try:
            users.set_password(a.name.lower(), temp, True)
        except Problem as e:
            sys.exit(str(e))
        print(f"Temporary password for {a.name.lower()}: {temp}")
        return

    if a.command == "backups":
        print("\n".join(app.extensions["store"].list_backups()) or "No backups yet.")
        return

    if a.command == "restore":
        if not a.name:
            sys.exit("Give the backup's name. To see them all: python app.py backups")
        try:
            app.extensions["store"].restore(a.name)
        except Problem as e:
            sys.exit(str(e))
        print(f"Restored {a.name}. The inventory from before this is in the backups too.")
        return

    if a.demo:
        from portal.demo import fill
        fill(app)
        print("\nDemo sign-ins (sample data only, do not use for real records):")
        print("  serverteam / demo-password     backoffice")
        print("  obsolescence / demo-password   report\n")
    elif not users.all():
        temp = secrets.token_urlsafe(10)
        users.create("admin", "admin", temp)
        print("\nFirst start. Sign in with this account, then choose your own password:")
        print(f"  username: admin\n  password: {temp}\n", flush=True)

    port = a.port or int(os.environ.get("PORT") or 8080)
    server = Server(("0.0.0.0", port), app, numthreads=16, server_name="dvx-inventory")
    if cert:
        from cheroot.ssl.builtin import BuiltinSSLAdapter
        server.ssl_adapter = BuiltinSSLAdapter(cert, key)
    print(f"Portal running on port {port}. On this machine: "
          f"{'https' if cert else 'http'}://localhost:{port}")
    print("Press Ctrl+C to stop.", flush=True)
    signal.signal(signal.SIGTERM, stop)  # what "docker stop" sends
    try:
        server.start()
    except KeyboardInterrupt:
        server.stop()
    except OSError as e:
        sys.exit(f"Could not start on port {port}: {e}")


if __name__ == "__main__":
    main()
