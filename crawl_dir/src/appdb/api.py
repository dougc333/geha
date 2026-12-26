"""Access control for every API route, plus the account, label, audit and approved-document routes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from aiohttp import web

from . import auth
from .auth import PERMISSIONS, AuthError, visible_labels
from .database import LABELS, Database, now_iso, write_audit
from .hidden import hidden_documents
from .pii import PERSONAL_KINDS, mask, mask_corpus_json
from .sync import sync

DB = web.AppKey("db", Database)
ROOTS = web.AppKey("sync_roots", tuple)
SYNC_LOCK = web.AppKey("sync_lock", asyncio.Lock)
SECURE_COOKIE = web.AppKey("secure_cookie", bool)
COOKIE = "crawl_session"
APP_HEADER = "X-Crawl-App"

# The permission each route needs. A route that is missing here is refused, so a new route
# stays closed until someone decides who may use it.
PUBLIC, SIGNED_IN = "public", "signed-in"
ROUTE_PERMISSIONS: dict[tuple[str, str], str] = {
    ("POST", "/api/login"): PUBLIC,
    ("GET", "/api/me"): SIGNED_IN,
    ("POST", "/api/logout"): SIGNED_IN,
    ("POST", "/api/password"): SIGNED_IN,
    ("GET", "/api/approved"): "approved.read",
    ("GET", "/api/approved/document"): "approved.read",
    ("GET", "/api/approved/pdf"): "approved.read",
    ("GET", "/api/raw-analysis"): "runs.read",
    ("POST", "/api/raw-analysis/scan"): "corpus.scan",
    ("POST", "/api/raw-analysis/schedule"): "corpus.scan",
    ("PATCH", "/api/raw-analysis/review"): "review.write",
    ("GET", "/api/raw-analysis/json/{name}"): "runs.read",
    ("GET", "/api/pipeline"): "runs.read",
    ("GET", "/api/pipeline/run"): "runs.read",
    ("GET", "/api/pipeline/page"): "runs.read",
    ("GET", "/api/pipeline/image"): "runs.read",
    ("GET", "/api/pipeline/search"): "runs.read",
    ("POST", "/api/pipeline/start"): "runs.start",
    ("POST", "/api/pipeline/start-older"): "runs.start",
    ("GET", "/api/pipeline/queue"): "runs.read",
    ("POST", "/api/pipeline/unqueue"): "runs.start",
    ("POST", "/api/pipeline/remove"): "labels.manage",
    ("POST", "/api/pipeline/mask"): "runs.start",
    ("POST", "/api/pipeline/review"): "runs.approve",
    ("POST", "/api/pipeline/approve"): "runs.approve",
    ("POST", "/api/pipeline/index"): "index.build",
    ("GET", "/api/guides"): "runs.read",
    ("GET", "/api/guides/document"): "runs.read",
    ("GET", "/api/guides/image"): "runs.read",
    ("POST", "/api/guides/build"): "runs.start",
    ("POST", "/api/guides/approve"): "runs.approve",
    ("GET", "/api/harness"): "runs.read",
    ("GET", "/api/harness/document"): "runs.read",
    ("GET", "/api/harness/page"): "runs.read",
    ("GET", "/api/harness/image"): "runs.read",
    ("POST", "/api/harness/check"): "runs.start",
    ("POST", "/api/harness/approve"): "runs.approve",
    ("GET", "/api/harness/docling"): "runs.read",
    ("POST", "/api/harness/docling"): "runs.start",
    ("GET", "/api/chunk-review"): "runs.read",
    ("POST", "/api/chunk-review"): "review.write",
    ("GET", "/api/chunk-review/run"): "runs.read",
    ("GET", "/api/chunk-review/image"): "runs.read",
    ("GET", "/api/plan-indexes"): "runs.read",
    ("POST", "/api/plan-indexes"): "index.build",
    ("POST", "/api/plan-indexes/chunk"): "runs.start",
    ("GET", "/api/plan-indexes/search"): "runs.read",
    ("GET", "/api/plan-indexes/pdf"): "runs.read",
    ("GET", "/api/documents"): "labels.manage",
    ("PATCH", "/api/documents/labels"): "labels.manage",
    ("POST", "/api/sync"): "labels.manage",
    ("GET", "/api/users"): "users.manage",
    ("POST", "/api/users"): "users.manage",
    ("PATCH", "/api/users/{username}"): "users.manage",
    ("GET", "/api/audit"): "audit.read",
}
# Still allowed while a temporary password is in place.
_BEFORE_PASSWORD_CHANGE = {"/api/me", "/api/logout", "/api/password"}


def username(request: web.Request) -> str:
    user = request.get("user")
    return user["username"] if user else "(no session)"


@web.middleware
async def access_control(request: web.Request, handler: Any) -> web.StreamResponse:
    resource = request.match_info.route.resource
    path = resource.canonical if resource else request.path
    if not request.path.startswith("/api/"):
        response = await handler(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    method = "GET" if request.method == "HEAD" else request.method
    needed = ROUTE_PERMISSIONS.get((method, path))
    if resource is not None and needed is None:
        raise web.HTTPForbidden(text="This route has no access rule.")
    # Another website can send a form or a simple request with the cookie, but not this header.
    if method != "GET" and APP_HEADER not in request.headers:
        raise web.HTTPForbidden(text=f"Missing {APP_HEADER} header.")
    if needed is not None and needed != PUBLIC:
        user = await asyncio.to_thread(auth.session_user, request.app[DB], request.cookies.get(COOKIE, ""))
        if user is None:
            raise web.HTTPUnauthorized(text="Sign in first.")
        if user["must_change_password"] and path not in _BEFORE_PASSWORD_CHANGE:
            raise web.HTTPForbidden(text="Choose a new password first.")
        if needed != SIGNED_IN and needed not in PERMISSIONS[user["role"]]:
            raise web.HTTPForbidden(text="Your role doesn't allow this.")
        request["user"] = user
    response = await handler(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


async def read_body(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as error:
        raise web.HTTPBadRequest(text="Expected JSON.") from error
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text="Expected a JSON object.")
    return body


def _me(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "username": user["username"], "role": user["role"],
        "must_change_password": bool(user["must_change_password"]),
        "permissions": sorted(PERMISSIONS[user["role"]]),
    }


# ------------------------------------------------------------------- masking for the older routes


def mask_corpus(db: Database, value: Any) -> Any:
    public = {
        row["rel_path"]
        for row in db.rows("SELECT f.rel_path FROM raw_files f JOIN documents d USING (sha256) WHERE d.label = 'public'")
    }
    return mask_corpus_json(value, public.__contains__)


# ------------------------------------------------------------------- session


async def post_login(request: web.Request) -> web.Response:
    body = await read_body(request)
    try:
        token = await asyncio.to_thread(
            auth.log_in, request.app[DB], str(body.get("username", "")).strip(), str(body.get("password", "")),
            request.remote or "",
        )
    except AuthError as error:
        raise web.HTTPUnauthorized(text=str(error)) from error
    response = web.json_response(_me(auth.session_user(request.app[DB], token)))
    response.set_cookie(
        COOKIE, token, max_age=auth.SESSION_SECONDS, httponly=True, samesite="Strict",
        secure=request.app[SECURE_COOKIE], path="/",
    )
    return response


async def get_me(request: web.Request) -> web.Response:
    return web.json_response(_me(request["user"]))


async def post_logout(request: web.Request) -> web.Response:
    auth.log_out(request.app[DB], request.cookies.get(COOKIE, ""))
    response = web.json_response({})
    response.del_cookie(COOKIE, path="/")
    return response


async def post_password(request: web.Request) -> web.Response:
    body = await read_body(request)
    try:
        await asyncio.to_thread(
            auth.change_password, request.app[DB], username(request),
            str(body.get("current", "")), str(body.get("new", "")),
        )
    except AuthError as error:
        raise web.HTTPUnprocessableEntity(text=str(error)) from error
    return web.json_response({})


# ------------------------------------------------------------------- approved documents


def _label_filter(role: str) -> tuple[str, tuple[str, ...]]:
    labels = visible_labels(role)
    return f"coalesce(d.label, 'unlabeled') IN ({', '.join('?' * len(labels))})", labels


def _approved(request: web.Request) -> dict[str, Any]:
    """The approved document named by ?id=, or 404 if the role may not see it."""
    where, labels = _label_filter(request["user"]["role"])
    row = request.app[DB].row(
        f"SELECT a.*, d.label, d.source_url FROM approved_documents a JOIN documents d USING (sha256) "
        f"WHERE a.id = ? AND {where}",
        (request.query.get("id", ""), *labels),
    )
    if row is None:
        raise web.HTTPNotFound(text="No such document, or your role can't open it.")
    return row


async def get_approved(request: web.Request) -> web.Response:
    db, query = request.app[DB], request.query.get("q", "").strip()
    where, labels = _label_filter(request["user"]["role"])
    columns = "a.id, a.family, a.document_id, a.version, a.status, a.page_count, d.label"
    if not query:
        return web.json_response(db.rows(
            f"SELECT {columns} FROM approved_documents a JOIN documents d USING (sha256) WHERE {where} "
            "ORDER BY a.family, a.document_id", labels,
        ))
    # Each word is quoted, so nothing typed is read as FTS syntax.
    words = " ".join('"' + word.replace('"', '""') + '"' for word in query.split()[:20])
    return web.json_response(db.rows(
        f"SELECT {columns}, s.page, snippet(page_search, 2, '', '', ' … ', 24) AS snippet "
        f"FROM page_search s JOIN approved_documents a ON a.id = s.approved_id JOIN documents d USING (sha256) "
        f"WHERE page_search MATCH ? AND {where} ORDER BY rank LIMIT 100",
        (words, *labels),
    ))


async def get_approved_document(request: web.Request) -> web.Response:
    db, row = request.app[DB], _approved(request)
    reveal = request.query.get("reveal") == "1"
    if reveal and "pii.reveal" not in PERMISSIONS[request["user"]["role"]]:
        raise web.HTTPForbidden(text="Only an admin can see unmasked text.")
    pages = db.rows("SELECT page, text FROM approved_pages WHERE approved_id = ? ORDER BY page", (row["id"],))
    removed = 0
    if reveal:
        db.audit(username(request), "pii.reveal", row["id"])
    elif row["label"] != "public":
        for page in pages:
            page["text"], counts = mask(page["text"])
            removed += sum(counts.values())
    pdf = row["label"] == "public" or "pii.reveal" in PERMISSIONS[request["user"]["role"]]
    return web.json_response({**row, "pages": pages, "values_removed": removed, "revealed": reveal, "pdf": pdf})


async def get_approved_pdf(request: web.Request) -> web.StreamResponse:
    """A PDF can't be masked, so only public ones are served to everyone."""
    row = _approved(request)
    if row["label"] != "public":
        if "pii.reveal" not in PERMISSIONS[request["user"]["role"]]:
            raise web.HTTPForbidden(text="The PDF can't be masked. Only an admin can open it.")
        request.app[DB].audit(username(request), "pii.reveal_pdf", row["id"])
    reviewed_root: Path = request.app[ROOTS][2]
    path = reviewed_root / row["family"] / row["document_id"] / row["version"] / "source.pdf"
    if not path.is_file():
        raise web.HTTPNotFound(text="No PDF is stored with this document.")
    return web.FileResponse(path, headers={"Content-Type": "application/pdf"})


# ------------------------------------------------------------------- labels


async def get_documents(request: web.Request) -> web.Response:
    db = request.app[DB]
    found: dict[str, dict[str, int]] = {}
    for row in db.rows("SELECT * FROM pii_findings"):
        found.setdefault(row["sha256"], {})[row["kind"]] = row["hits"]
    documents = db.rows(
        "SELECT d.*, (SELECT count(*) FROM runs r WHERE r.sha256 = d.sha256) AS runs, "
        "(SELECT count(*) FROM approved_documents a WHERE a.sha256 = d.sha256) AS approved, "
        "EXISTS (SELECT 1 FROM runs r WHERE r.sha256 = d.sha256) "
        "OR EXISTS (SELECT 1 FROM approved_documents a WHERE a.sha256 = d.sha256) "
        "OR EXISTS (SELECT 1 FROM raw_scans s WHERE s.sha256 = d.sha256 AND s.has_text) AS scanned, "
        "EXISTS (SELECT 1 FROM raw_files f WHERE f.sha256 = d.sha256) "
        "AND NOT EXISTS (SELECT 1 FROM raw_scans s WHERE s.sha256 = d.sha256) AS scan_pending "
        "FROM documents d ORDER BY d.family, d.title"
    )
    hidden = hidden_documents(db, request.app[ROOTS][0])
    documents = [document for document in documents if document["sha256"] not in hidden]
    for document in documents:
        document["findings"] = found.get(document["sha256"], {})
    return web.json_response(documents)


async def patch_labels(request: web.Request) -> web.Response:
    db, body = request.app[DB], await read_body(request)
    label, hashes = body.get("label"), body.get("sha256")
    if label not in LABELS:
        raise web.HTTPUnprocessableEntity(text=f"Label must be one of: {', '.join(LABELS)}.")
    if not isinstance(hashes, list) or not hashes or not all(isinstance(item, str) for item in hashes):
        raise web.HTTPUnprocessableEntity(text="Pick at least one document.")
    with db.connect() as conn:
        if label == "public" and not body.get("confirm_personal"):
            flagged = {
                row["sha256"] for row in conn.execute("SELECT sha256, kind FROM pii_findings")
                if row["kind"] in PERSONAL_KINDS
            } & set(hashes)
            if flagged:
                raise web.HTTPConflict(
                    text=f"{len(flagged)} of these may hold personal details. Check them, then confirm."
                )
        changed = 0
        for digest in dict.fromkeys(hashes):
            old = conn.execute("SELECT label FROM documents WHERE sha256 = ?", (digest,)).fetchone()
            if old is None or old["label"] == label:
                continue
            conn.execute(
                "UPDATE documents SET label = ?, labeled_by = ?, labeled_at = ? WHERE sha256 = ?",
                (label, username(request), now_iso(), digest),
            )
            write_audit(conn, username(request), "document.label", digest, old=old["label"], new=label)
            changed += 1
    return web.json_response({"changed": changed})


async def run_sync(app: web.Application) -> dict[str, int]:
    async with app[SYNC_LOCK]:
        return await asyncio.to_thread(sync, app[DB], *app[ROOTS])


async def post_sync(request: web.Request) -> web.Response:
    return web.json_response(await run_sync(request.app))


# ------------------------------------------------------------------- users and audit


async def get_users(request: web.Request) -> web.Response:
    return web.json_response(request.app[DB].rows(
        "SELECT username, role, active, must_change_password, created_at FROM users ORDER BY username"
    ))


async def post_users(request: web.Request) -> web.Response:
    body = await read_body(request)
    try:
        await asyncio.to_thread(
            auth.create_user, request.app[DB], str(body.get("username", "")).strip(), str(body.get("password", "")),
            str(body.get("role", "")), by=username(request),
        )
    except AuthError as error:
        raise web.HTTPUnprocessableEntity(text=str(error)) from error
    return web.json_response({}, status=201)


async def patch_user(request: web.Request) -> web.Response:
    body = await read_body(request)
    active, password = body.get("active"), body.get("password")
    if active is not None and not isinstance(active, bool):
        raise web.HTTPUnprocessableEntity(text="active must be true or false.")
    try:
        await asyncio.to_thread(
            auth.update_user, request.app[DB], request.match_info["username"], by=username(request),
            role=body.get("role"), active=active, password=None if password is None else str(password),
        )
    except AuthError as error:
        raise web.HTTPUnprocessableEntity(text=str(error)) from error
    return web.json_response({})


async def get_audit(request: web.Request) -> web.Response:
    rows = request.app[DB].rows("SELECT * FROM audit_log ORDER BY id DESC LIMIT 500")
    for row in rows:
        row["detail"] = json.loads(row["detail"])
    return web.json_response(rows)


def add_access_control(
    app: web.Application, db: Database, roots: tuple[Path, Path, Path], *, secure_cookie: bool
) -> None:
    """Attach the database, the middleware and these routes. ``roots`` is crawl, runs, reviewed."""
    app[DB], app[ROOTS] = db, roots
    app[SYNC_LOCK], app[SECURE_COOKIE] = asyncio.Lock(), secure_cookie
    app.middlewares.append(access_control)
    app.router.add_post("/api/login", post_login)
    app.router.add_get("/api/me", get_me)
    app.router.add_post("/api/logout", post_logout)
    app.router.add_post("/api/password", post_password)
    app.router.add_get("/api/approved", get_approved)
    app.router.add_get("/api/approved/document", get_approved_document)
    app.router.add_get("/api/approved/pdf", get_approved_pdf)
    app.router.add_get("/api/documents", get_documents)
    app.router.add_patch("/api/documents/labels", patch_labels)
    app.router.add_post("/api/sync", post_sync)
    app.router.add_get("/api/users", get_users)
    app.router.add_post("/api/users", post_users)
    app.router.add_patch("/api/users/{username}", patch_user)
    app.router.add_get("/api/audit", get_audit)
