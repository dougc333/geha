"""Accounts, sessions and roles."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time

from .database import Database, now_iso, write_audit

SESSION_SECONDS = 12 * 3600
MIN_PASSWORD = 8
MAX_FAILURES, FAILURE_WINDOW = 5, 15 * 60
_ITERATIONS = 600_000
_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@\-]{1,63}")

_VIEW = {"approved.read"}
_RUNS = _VIEW | {"runs.read"}
PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset(_VIEW),
    "operator": frozenset(_RUNS | {"corpus.scan", "runs.start", "index.build"}),
    "reviewer": frozenset(_RUNS | {"review.write", "runs.approve"}),
    "admin": frozenset(
        _RUNS
        | {"corpus.scan", "runs.start", "index.build", "review.write", "runs.approve"}
        | {"labels.manage", "users.manage", "audit.read", "pii.reveal"}
    ),
}
ROLES = tuple(PERMISSIONS)


class AuthError(ValueError):
    """The message is safe to show to the person."""


def visible_labels(role: str) -> tuple[str, ...]:
    """Labels a role may open among approved documents. 'unlabeled' is a document with no label."""
    if role in ("reviewer", "admin"):
        return ("public", "internal", "contains_pii", "unlabeled")
    return ("public", "internal")


def hash_password(password: str, *, salt: bytes | None = None, iterations: int = _ITERATIONS) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def check_password(password: str, stored: str) -> bool:
    _, iterations, salt, _ = stored.split("$")
    return hmac.compare_digest(hash_password(password, salt=base64.b64decode(salt), iterations=int(iterations)), stored)


# Checked when the username is unknown, so the answer takes as long either way.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _validate_password(password: str, username: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters for the password.")
    if len(password) > 256:
        raise AuthError("Use at most 256 characters for the password.")
    if username.casefold() in password.casefold():
        raise AuthError("The password can't contain the username.")


def create_user(
    db: Database, username: str, password: str, role: str, *, by: str, must_change: bool = True
) -> None:
    if not _USERNAME.fullmatch(username):
        raise AuthError("Use 2 to 64 letters, numbers or . _ @ - for the username.")
    if role not in ROLES:
        raise AuthError(f"Role must be one of: {', '.join(ROLES)}.")
    _validate_password(password, username)
    password_hash = hash_password(password)
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise AuthError("That username is taken.")
        conn.execute(
            "INSERT INTO users (username, password_hash, role, must_change_password, created_at) VALUES (?, ?, ?, ?, ?)",
            (username, password_hash, role, int(must_change), now_iso()),
        )
        write_audit(conn, by, "user.create", username, role=role)


def update_user(
    db: Database, username: str, *, by: str, role: str | None = None, active: bool | None = None,
    password: str | None = None,
) -> None:
    """Change a role, turn an account on or off, or set a temporary password. Ends the user's sessions."""
    if role is not None and role not in ROLES:
        raise AuthError(f"Role must be one of: {', '.join(ROLES)}.")
    password_hash = None
    if password is not None:
        _validate_password(password, username)
        password_hash = hash_password(password)
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if user is None:
            raise AuthError("No such user.")
        new_role = role or user["role"]
        new_active = user["active"] if active is None else int(active)
        if user["role"] == "admin" and user["active"] and (new_role != "admin" or not new_active):
            admins = conn.execute("SELECT count(*) FROM users WHERE role = 'admin' AND active = 1").fetchone()[0]
            if admins == 1:
                raise AuthError("This is the only active admin. Add another admin first.")
        conn.execute("UPDATE users SET role = ?, active = ? WHERE username = ?", (new_role, new_active, username))
        if password_hash:
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE username = ?",
                (password_hash, username),
            )
        conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
        write_audit(
            conn, by, "user.update", user["username"], role=new_role, active=bool(new_active),
            password_reset=password is not None,
        )


def change_password(db: Database, username: str, current: str, new: str) -> None:
    """Change one's own password. Ends every session, so the person signs in again."""
    user = db.row("SELECT * FROM users WHERE username = ?", (username,))
    if user is None or not check_password(current, user["password_hash"]):
        raise AuthError("The current password is wrong.")
    if current == new:
        raise AuthError("Choose a password that differs from the current one.")
    _validate_password(new, username)
    password_hash = hash_password(new)
    with db.connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE username = ?",
            (password_hash, username),
        )
        conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
        write_audit(conn, username, "user.password_change", username)


def log_in(db: Database, username: str, password: str, address: str) -> str:
    """Return a session token, or raise AuthError."""
    now = time.time()
    with db.connect() as conn:
        conn.execute("DELETE FROM login_failures WHERE at < ?", (now - FAILURE_WINDOW,))
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        failures = conn.execute(
            "SELECT count(*) FROM login_failures WHERE username = ? AND address = ?", (username, address)
        ).fetchone()[0]
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        any_user = conn.execute("SELECT 1 FROM users").fetchone()
    if not any_user:
        raise AuthError("No accounts exist yet. Create the first admin from the terminal (see stats_app/README.md).")
    if failures >= MAX_FAILURES:
        raise AuthError("Too many failed attempts. Try again in 15 minutes.")
    correct = check_password(password, user["password_hash"] if user else _DUMMY_HASH)
    if not (user and correct and user["active"]):
        with db.connect() as conn:
            conn.execute("INSERT INTO login_failures VALUES (?, ?, ?)", (username, address, now))
            write_audit(conn, user["username"] if user else "(unknown)", "login.failed", address=address)
        raise AuthError("Wrong username or password.")
    token = secrets.token_urlsafe(32)
    with db.connect() as conn:
        conn.execute("DELETE FROM login_failures WHERE username = ? AND address = ?", (username, address))
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?)", (_token_hash(token), user["username"], now + SESSION_SECONDS)
        )
        write_audit(conn, user["username"], "login", address=address)
    return token


def session_user(db: Database, token: str) -> dict | None:
    """The signed-in user, read fresh each time so a role change applies at once."""
    if not token:
        return None
    return db.row(
        "SELECT u.username, u.role, u.must_change_password FROM sessions s JOIN users u USING (username) "
        "WHERE s.token_hash = ? AND s.expires_at > ? AND u.active = 1",
        (_token_hash(token), time.time()),
    )


def log_out(db: Database, token: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
