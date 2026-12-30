"""Record what the stats server answers, for the read-only copy of its app on GitHub Pages.

    python -m crawl_dir.src.export_site          # writes crawl_dir/stats_app/saved

It asks the real server, in this process, on a copy of the database, as a new "operator": an account
that sees public documents and can't open anything else. It stops if a document that isn't public
would be written. Page images and PDFs aren't saved here; ``site_files`` makes them from ``raw/``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from .appdb.api import COOKIE
from .appdb.auth import create_user
from .appdb.database import Database
from .stats_server import create_app

CRAWL_DIR = Path(__file__).resolve().parents[1]
SITE_DATA = CRAWL_DIR / "stats_app" / "saved"
RAW_JSON = (
    "corpus_analysis", "duplicate_clusters", "shingle_pairs", "download_audit", "review_decisions",
    "ingestion_schedule", "documents_manifest", "download_run", "download_catalog_run",
)
# Account names mean nothing to a visitor.
PEOPLE = {"started_by", "approved_by", "built_by", "reviewer", "labeled_by", "created_by"}


def slug(identifier: str) -> str:
    return identifier.replace("/", "__")


def without_people(value: Any, home: str) -> Any:
    """The same JSON without account names or the path of the computer that made it."""
    if isinstance(value, dict):
        return {k: "reviewer" if k in PEOPLE and v else without_people(v, home) for k, v in value.items()}
    if isinstance(value, list):
        return [without_people(item, home) for item in value]
    return value.replace(home, "") if isinstance(value, str) else value


def only_public(item: dict[str, Any]) -> None:
    if item["label"] != "public":
        raise SystemExit(f"Not exported: {item.get('id') or item.get('title')} isn't labeled public.")


def save_search(path: Path, documents: list[dict[str, Any]]) -> None:
    """The approved pages as one FTS5 file, with the same table and tokenizer as the app's database."""
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE VIRTUAL TABLE page_search USING fts5(approved_id UNINDEXED, page UNINDEXED, body, tokenize = 'porter unicode61')"
        )
        connection.executemany("INSERT INTO page_search VALUES (?, ?, ?)", [
            (document["id"], page["page"], page["text"]) for document in documents for page in document["pages"]
        ])


async def export(database: Path, out: Path, home: str) -> dict[str, int]:
    password = secrets.token_urlsafe(24)
    create_user(Database(database), "site-export", password, "operator", by="export_site", must_change=False)
    app = create_app(CRAWL_DIR / "runs", db_path=database)
    async with TestClient(TestServer(app)) as client:
        login = await client.post("/api/login", json={"username": "site-export", "password": password}, headers={"X-Crawl-App": "1"})
        login.raise_for_status()
        headers = {"Cookie": f"{COOKIE}={login.cookies[COOKIE].value}"}

        async def get(path: str, **query: Any) -> Any:
            response = await client.get(f"{path}?{urlencode(query)}" if query else path, headers=headers)
            if response.status != 200:
                raise SystemExit(f"{path} {query}: {response.status} {await response.text()}")
            return without_people(await response.json(), home)

        def save(name: str, value: Any) -> None:
            path = out / f"{name}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

        with closing(sqlite3.connect(database)) as connection:
            raw = dict(connection.execute("SELECT sha256, min(rel_path) FROM raw_files GROUP BY sha256"))
            label = dict(connection.execute("SELECT sha256, label FROM documents"))
        # Every id that has page images or a PDF, and the public file in raw/ they come from.
        sources: dict[str, dict[str, str]] = {"runs": {}, "harness": {}, "guides": {}, "approved": {}, "pdfs": {}}

        def source(kind: str, identifier: str, digest: str) -> None:
            if label.get(digest) != "public" or digest not in raw:
                raise SystemExit(f"Not exported: {identifier} has no public PDF in raw/.")
            sources[kind][identifier] = raw[digest]

        pipeline = await get("/api/pipeline")
        save("pipeline", pipeline)
        for item in pipeline["documents"]:
            if item["run"] and not item["removed"]:
                only_public(item)
                run = await get("/api/pipeline/run", id=item["run"])
                pages = {page["page"]: await get("/api/pipeline/page", id=item["run"], page=page["page"]) for page in run["pages"]}
                # The page and its approvals are the same for every role; approving is not.
                save(f"run/{slug(item['run'])}", {"run": {**run, "cannot_approve": "This is a read-only copy."}, "pages": pages})
                source("runs", item["run"], item["sha256"])

        chunked = await get("/api/chunk-review")
        save("chunk-review", chunked)
        for item in chunked:
            only_public(item)
            save(f"chunks/{slug(item['id'])}", await get("/api/chunk-review/run", id=item["id"]))
            source("runs", item["id"], item["sha256"])

        policies = await get("/api/harness")
        save("harness", policies)
        by_name = {Path(path).stem: digest for digest, path in raw.items()}
        for item in policies:
            only_public(item)
            pages = {n: await get("/api/harness/page", id=item["id"], page=n) for n in range(1, item["pages"] + 1)}
            save(f"harness/{item['id']}", {"document": await get("/api/harness/document", id=item["id"]), "pages": pages})
            source("harness", item["id"], by_name[item["id"]])

        guides = await get("/api/guides")
        save("guides", guides)
        for item in guides:
            save(f"guide/{item['id']}", await get("/api/guides/document", id=item["id"]))
            source("guides", item["id"], by_name[item["id"]])

        indexes = await get("/api/plan-indexes")
        save("plan-indexes", indexes)
        for index in indexes["indexes"]:
            for document in index["documents"]:
                only_public(document)
                source("pdfs", document["sha256"], document["sha256"])
            if index["built_at"]:
                (out / "index").mkdir(exist_ok=True)
                with closing(sqlite3.connect(out / "index" / f"{index['key']}.sqlite")) as copy, closing(
                    sqlite3.connect(CRAWL_DIR / "index" / "plans" / f"{index['key']}.sqlite")
                ) as original:
                    original.backup(copy)
                    copy.execute("UPDATE meta SET value = 'reviewer' WHERE key = 'built_by'")
                    copy.commit()
                    copy.execute("VACUUM")

        approved, texts = await get("/api/approved"), []
        save("approved", approved)
        for item in approved:
            only_public(item)
            document = await get("/api/approved/document", id=item["id"])
            texts.append(document)
            save(f"approved/{slug(item['id'])}", document)
            source("approved", item["id"], document["sha256"])
        save_search(out / "index" / "approved.sqlite", texts)

        save("raw-analysis", await get("/api/raw-analysis"))
        for name in RAW_JSON:
            save(f"raw/{name}", await get(f"/api/raw-analysis/json/{name}"))
        save("sources", {"recorded_at": datetime.now(timezone.utc).isoformat(), **sources})
    return {kind: len(found) for kind, found in sources.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=CRAWL_DIR / "data" / "app.db")
    parser.add_argument("--out", type=Path, default=SITE_DATA)
    parser.add_argument("--home", default="/Users/dc/geha/", help="path to leave out of the saved text")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        database, out = Path(folder) / "app.db", Path(folder) / "saved"
        out.mkdir()
        with closing(sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)) as original, closing(
            sqlite3.connect(database)
        ) as copy:
            original.backup(copy)
        counts = asyncio.run(export(database, out, args.home))
        if args.out.exists():
            shutil.rmtree(args.out)
        shutil.copytree(out, args.out)
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
