"""Accounts, kept in users.json beside the inventory. Passwords are stored hashed."""
import re
import secrets
import threading
import time
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from .store import JsonFile, Problem

ROLES = {
    "admin": "Administrator",
    "editor": "Server team",
    "viewer": "Obsolescence manager",
}
MIN_PASSWORD = 10
MAX_FAILS, LOCK_SECONDS = 5, 300
_DUMMY = generate_password_hash("not a real password")


class Users:
    def __init__(self, folder):
        self.file = JsonFile(Path(folder) / "users.json", dict)
        self.fails = {}
        self.fail_lock = threading.Lock()

    def all(self):
        return self.file.read()

    def get(self, name):
        return self.all().get(name)

    def _save(self, users):
        self.file.save(users)
        try:
            self.file.path.chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def _check_password(password):
        if len(password or "") < MIN_PASSWORD:
            raise Problem(f"Use a password of at least {MIN_PASSWORD} characters.")

    def create(self, name, role, password, must_change=True):
        name = (name or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,39}", name):
            raise Problem("Use 2 to 40 letters, digits, dots, dashes or underscores for the username.")
        if role not in ROLES:
            raise Problem("Choose a role.")
        self._check_password(password)
        with self.file.lock:
            users = dict(self.all())
            if name in users:
                raise Problem(f"{name} already has an account.")
            users[name] = {"role": role, "hash": generate_password_hash(password),
                           "stamp": secrets.token_hex(8), "must_change": must_change}
            self._save(users)
        return name

    def set_password(self, name, password, must_change):
        self._check_password(password)
        with self.file.lock:
            users = dict(self.all())
            if name not in users:
                raise Problem("That account no longer exists.", 404)
            # A new stamp signs out every browser that used the old password.
            users[name] = {**users[name], "hash": generate_password_hash(password),
                           "stamp": secrets.token_hex(8), "must_change": must_change}
            self._save(users)

    def _guard_last_admin(self, users, name):
        if users[name]["role"] == "admin" and \
                sum(u["role"] == "admin" for u in users.values()) == 1:
            raise Problem("This is the only administrator. Make someone else one first.")

    def set_role(self, name, role):
        if role not in ROLES:
            raise Problem("Choose a role.")
        with self.file.lock:
            users = dict(self.all())
            if name not in users:
                raise Problem("That account no longer exists.", 404)
            if role != "admin":
                self._guard_last_admin(users, name)
            users[name] = {**users[name], "role": role}
            self._save(users)

    def delete(self, name):
        with self.file.lock:
            users = dict(self.all())
            if name not in users:
                raise Problem("That account no longer exists.", 404)
            self._guard_last_admin(users, name)
            del users[name]
            self._save(users)

    def sign_in(self, name, password, address):
        name = (name or "").strip().lower()
        key, now = (address, name), time.time()
        with self.fail_lock:
            self.fails = {k: v for k, v in self.fails.items() if v[1] > now}
            count = self.fails.get(key, (0, 0))[0]
            if count >= MAX_FAILS:
                raise Problem("Too many wrong passwords. Wait five minutes and try again.", 429)
            # Count the attempt before checking, so parallel guesses can't slip through.
            self.fails[key] = (count + 1, now + LOCK_SECONDS)
        user = self.get(name)
        good = check_password_hash(user["hash"] if user else _DUMMY, password or "")
        if not (user and good):
            raise Problem("Wrong username or password.", 401)
        with self.fail_lock:
            self.fails.pop(key, None)
        return name, user
