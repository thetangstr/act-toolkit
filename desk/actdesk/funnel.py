"""Count the desk's funnel per caller kind with python3 -m actdesk.funnel --settings FILE."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from actdesk.settings import load_settings


CALLERS = ("front_door", "poppy", "token")
# Journal event kinds per stage. Booked counts every completed write: bookings, changes and cancellations.
# Quoted counts every quote issued, including the fresh quote after an expiry and each replay of an expired request.
STAGES = {
    "quoted": ("quoted",), "approved": ("approved",), "booked": ("booked", "changed", "cancelled"),
    "refused": ("refused", "approval_refused"), "expired": ("quote_expired", "approval_expired"),
    "orphaned": ("orphaned",),  # customers a page visitor created, then lost with its cookie
}


def funnel(state_dir):
    """Return counts only: no customer, booking or approval identifiers leave the journal."""
    stage_of = {kind: stage for stage, kinds in STAGES.items() for kind in kinds}
    counts = {caller: dict.fromkeys(STAGES, 0) for caller in CALLERS}
    database = (Path(state_dir) / "desk.sqlite3").resolve()
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT kind, json_extract(detail_json, '$.caller') FROM events").fetchall()
    for kind, caller in rows:
        if kind in stage_of:
            # Events from 0.5 desks carry no caller; those desks only had bearer-token callers.
            counts.setdefault(caller or "token", dict.fromkeys(STAGES, 0))[stage_of[kind]] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(
        description="Count quoted, approved, booked, refused, expired and orphaned per caller kind")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--settings", help="The desk's desk.json; the funnel reads its state_dir")
    source.add_argument("--state-dir", help="The desk's state folder")
    args = parser.parse_args()
    try:
        state_dir = args.state_dir or load_settings(args.settings, os.environ).state_dir
        print(json.dumps(funnel(state_dir), indent=2))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Could not read the desk journal: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
