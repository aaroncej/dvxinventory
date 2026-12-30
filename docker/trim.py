"""Image build only: remove the parts of Python the portal never uses, and what the package manager left behind."""
import os
import shutil
import sys
from pathlib import Path

lib = Path(sys.prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}"
# pip and ensurepip carry their own copies of urllib3, msgpack and setuptools
for name in ("ensurepip", "sqlite3", "idlelib", "curses", "dbm/sqlite3.py"):
    path = lib / name
    shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
shutil.rmtree(lib / "site-packages")
(lib / "site-packages").mkdir()
for module in ("_sqlite3", "_curses", "_curses_panel", "readline", "_gdbm", "_dbm", "_bz2", "_lzma", "_uuid"):
    for file in (lib / "lib-dynload").glob(f"{module}.*"):
        file.unlink()

# Commands that pointed at the removed shell, and pip's own commands
for folder in ("/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/local/bin"):
    if os.path.isdir(folder):
        for file in Path(folder).iterdir():
            if (file.is_symlink() and not file.exists()) or file.name.startswith(("pip", "idle")):
                file.unlink()

os.makedirs("/tmp", exist_ok=True)
os.chmod("/tmp", 0o1777)
os.unlink(__file__)

for gone in ("/bin/sh", "/bin/busybox", "/sbin/apk"):
    if os.path.lexists(gone):
        sys.exit(f"{gone} is still in the image. Check the apk del step in the Dockerfile.")
