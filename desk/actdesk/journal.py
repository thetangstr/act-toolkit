"""The desk's approval, write, and event records."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from time import time


DAY = 86400  # covers every rate-limit, lock and backoff window in identity.py
# Event kinds deleted 90 days after they happen. Every other kind stays: booked, changed and cancelled are the
# booking record, and status reads cancelled. Writes and approvals stay for confirm's at-most-once and replays.
PURGED_EVENTS = ("quoted", "approved", "declined", "refused", "approval_refused", "quote_expired", "approval_expired",
                 "terms_changed", "orphaned", "clash", "cancel_unverified", "not_booked", "party_unavailable",
                 "claim_started", "claim_refused", "claimed", "links_revoked")

_SCHEMA = (
"""CREATE TABLE IF NOT EXISTS approvals (
    id TEXT NOT NULL PRIMARY KEY,
    customer TEXT NOT NULL,
    kind TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    terms_json TEXT NOT NULL,
    args_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open', 'used', 'stale')),
    created_at REAL NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS writes (
    customer TEXT NOT NULL,
    request_key TEXT,
    approval_id TEXT NOT NULL UNIQUE,
    marker TEXT,
    reference TEXT,
    result_json TEXT,
    state TEXT NOT NULL CHECK (state IN ('pending', 'done', 'failed')),
    UNIQUE (customer, request_key)
)""",
"""CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    customer TEXT NOT NULL,
    kind TEXT NOT NULL,
    reference TEXT,
    detail_json TEXT NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS customers (
    alias TEXT NOT NULL PRIMARY KEY,
    contact TEXT NOT NULL,
    native_id TEXT NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS guests (
    ref TEXT NOT NULL PRIMARY KEY,
    customer_json TEXT NOT NULL,
    verified INTEGER NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS made (
    customer TEXT NOT NULL PRIMARY KEY,
    phone TEXT
)""",
"""CREATE TABLE IF NOT EXISTS claims (
    key TEXT NOT NULL PRIMARY KEY,
    ref TEXT NOT NULL,
    customer_json TEXT,
    salt TEXT NOT NULL,
    digest TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    expires_at REAL NOT NULL,
    used INTEGER NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS hits (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    at REAL NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS door_jtis (
    jti TEXT NOT NULL PRIMARY KEY,
    exp INTEGER NOT NULL
)""",
"""CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    phone TEXT NOT NULL,
    body TEXT NOT NULL
)""",
)


class Journal:
    def __init__(self, state_dir: str | Path, clock=time):
        directory = Path(state_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.path, self.clock = directory / "desk.sqlite3", clock
        with self.transaction() as db:
            for statement in _SCHEMA:
                db.execute(statement)
            for operation in ("UPDATE", "DELETE", "INSERT"):
                # An explicit existing ID also forbids INSERT OR REPLACE. Only the purge deletes, and only purged kinds.
                guard = {"INSERT": "WHEN EXISTS (SELECT 1 FROM events WHERE id = NEW.id)",
                         "DELETE": f"WHEN OLD.kind NOT IN ({', '.join(map(repr, PURGED_EVENTS))})"}.get(operation, "")
                db.execute(f"DROP TRIGGER IF EXISTS events_no_{operation.lower()}")  # so the guard follows this list
                db.execute(f"""CREATE TRIGGER events_no_{operation.lower()}
                    BEFORE {operation} ON events {guard}
                    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END""")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def customer_id(self, alias, contact):
        with self.transaction() as db:
            row = db.execute("SELECT native_id FROM customers WHERE alias = ? AND contact = ?",
                             (alias, contact)).fetchone()
        return row["native_id"] if row else None

    def remember_customer(self, alias, contact, native_id):
        with self.transaction() as db:
            db.execute("""INSERT INTO customers VALUES (?, ?, ?)
                       ON CONFLICT(alias) DO UPDATE SET contact = excluded.contact, native_id = excluded.native_id""",
                       (alias, contact, native_id))

    def forget_customer(self, alias, contact, native_id):
        with self.transaction() as db:
            db.execute("DELETE FROM customers WHERE alias = ? AND contact = ? AND native_id = ?",
                       (alias, contact, native_id))

    def cancelled_at(self, customer_id, reference):
        with self.transaction() as db:
            row = db.execute("""SELECT at FROM events WHERE customer = ? AND reference = ?
                                AND kind = 'cancelled' ORDER BY id DESC LIMIT 1""",
                             (customer_id, reference)).fetchone()
        return row["at"] if row else None

    def append_event(
        self, customer: str, kind: str, reference: str | None, detail: dict,
        db: sqlite3.Connection | None = None,
    ) -> None:
        with (self.transaction() if db is None else nullcontext(db)) as connection:
            connection.execute(
                "INSERT INTO events (at, customer, kind, reference, detail_json) VALUES (?, ?, ?, ?, ?)",
                (self.clock(), customer, kind, reference, json.dumps(detail, ensure_ascii=False, allow_nan=False)),
            )

    def purge(self, now):
        """Apply the retention table in REFERENCE.md. No live check reads a row past its window."""
        with self.transaction() as db:
            db.execute("DELETE FROM door_jtis WHERE exp <= ?", (now,))
            db.execute("DELETE FROM claims WHERE expires_at <= ?", (now - DAY,))
            db.execute("DELETE FROM outbox WHERE at <= ?", (now - DAY,))
            db.execute("DELETE FROM hits WHERE at <= ?", (now - DAY,))
            # Approvals never confirmed (open past expiry, or declined) are funnel data. Confirm's at-most-once and
            # replays read only approvals with a writes row; a purged one answers approval_unknown.
            db.execute("""DELETE FROM approvals WHERE created_at <= ?
                          AND NOT EXISTS (SELECT 1 FROM writes WHERE approval_id = approvals.id)""", (now - 90 * DAY,))
            db.execute(f"DELETE FROM events WHERE at <= ? AND kind IN ({', '.join('?' * len(PURGED_EVENTS))})",
                       (now - 90 * DAY, *PURGED_EVENTS))
