"""List and revoke guest links with python3 -m actdesk.links --settings FILE list | revoke."""

import argparse
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from actdesk.identity import OF_CUSTOMER, unlink
from actdesk.journal import Journal
from actdesk.settings import load_settings


KINDS = ("front_door", "poppy", "cookie")  # the source kind is the stored reference's prefix


def links(state_dir):
    """Per linked customer: native ID, links, verified links, and links per source kind. Never a reference."""
    kinds = ", ".join(f"SUM(ref GLOB '{kind}:*')" for kind in KINDS)
    database = (Path(state_dir) / "desk.sqlite3").resolve()
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
        return db.execute(f"""SELECT CAST(json_extract(customer_json, '$.id') AS TEXT) AS id,
                COUNT(*), SUM(verified), {kinds} FROM guests GROUP BY id ORDER BY id""").fetchall()


def _count(number, noun):
    return f"{number} {noun}{'' if number == 1 else 's'}"


def revoke(journal, customer=None):
    """Delete every link to this customer, or to every customer, and the live codes their references started."""
    where = (OF_CUSTOMER, customer) if customer is not None else ("1",)
    with journal.transaction() as db:
        count = unlink(db, *where)
        journal.append_event(customer or "", "links_revoked", None, {"count": count, "by": "operator"}, db=db)
    return count


def main():
    parser = argparse.ArgumentParser(description="List or revoke the links between guest references and customers")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--settings", help="The desk's desk.json; the command uses its state_dir")
    source.add_argument("--state-dir", help="The desk's state folder")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="Count the links per customer")
    revoking = commands.add_parser("revoke", help="Delete links, and the codes their references started")
    target = revoking.add_mutually_exclusive_group(required=True)
    target.add_argument("--customer", help="The booking system's customer ID")
    target.add_argument("--all", action="store_true", help="Every link to every customer; needs --yes")
    revoking.add_argument("--yes", action="store_true", help="Confirm --all")
    args = parser.parse_args()
    try:
        state_dir = args.state_dir or load_settings(args.settings, os.environ).state_dir
        if not (Path(state_dir) / "desk.sqlite3").is_file():
            raise OSError(f"no desk journal in {state_dir}")
        if args.command == "list":
            for customer, total, verified, *kinds in links(state_dir):
                print("\t".join([customer, f"links {total}", f"verified {verified}",
                                 *(f"{kind} {count}" for kind, count in zip(KINDS, kinds))]))
        elif args.all and not args.yes:
            rows = links(state_dir)
            print(f"Would revoke {_count(sum(row[1] for row in rows), 'link')} to {_count(len(rows), 'customer')}. "
                  "Add --yes to revoke them.")
            return 1
        else:
            print(f"Revoked {_count(revoke(Journal(state_dir), args.customer), 'link')}.")
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Could not use the desk journal: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
