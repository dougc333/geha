"""Set up accounts and labels from the terminal.

    python -m crawl_dir.src.appdb.manage create-admin NAME
    python -m crawl_dir.src.appdb.manage reset-password NAME
    python -m crawl_dir.src.appdb.manage sync
    python -m crawl_dir.src.appdb.manage status
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from .auth import MIN_PASSWORD, AuthError, create_user, update_user
from .database import Database
from .sync import sync

CRAWL_DIR = Path(__file__).resolve().parents[2]


def _ask_password() -> str:
    first = getpass.getpass(f"Password ({MIN_PASSWORD} characters or more): ")
    if first != getpass.getpass("Repeat it: "):
        raise AuthError("The two passwords differ.")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=CRAWL_DIR / "data" / "app.db")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("create-admin", "reset-password"):
        commands.add_parser(name).add_argument("username")
    commands.add_parser("sync")
    commands.add_parser("status")
    args = parser.parse_args(argv)
    db = Database(args.db)
    try:
        if args.command == "create-admin":
            create_user(db, args.username, _ask_password(), "admin", by="terminal", must_change=False)
            print(f"Created admin {args.username}.")
        elif args.command == "reset-password":
            update_user(db, args.username, by="terminal", password=_ask_password())
            print("Password reset. They must choose a new one at the next sign-in.")
        elif args.command == "sync":
            print(sync(db, CRAWL_DIR, CRAWL_DIR / "runs", CRAWL_DIR / "reviewed"))
        else:
            for table in ("documents", "runs", "approved_documents", "users", "audit_log"):
                print(f"{table:20}{db.row(f'SELECT count(*) AS n FROM {table}')['n']}")
            print(f"{'unlabeled':20}{db.row('SELECT count(*) AS n FROM documents WHERE label IS NULL')['n']}")
    except AuthError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
