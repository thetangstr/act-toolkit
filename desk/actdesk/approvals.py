"""Single-use approvals for the exact terms shown to a customer."""

import json
import secrets
from contextlib import nullcontext
from sqlite3 import Connection, Row
from time import time
from typing import Literal

from actdesk.journal import Journal
from actdesk.terms import APPROVAL_MINUTES, fingerprint


class ApprovalRefused(Exception):
    def __init__(self, reason: Literal["unknown", "other_customer", "used", "stale", "expired"]):
        super().__init__(reason)
        self.reason = reason


def issue(
    journal: Journal, customer_id: str, kind: str, terms: dict, args: dict,
    db: Connection | None = None, *, now: float | None = None,
) -> str:
    approval_id = secrets.token_urlsafe(16)
    terms_json = json.dumps(terms, ensure_ascii=False, allow_nan=False)
    args_json = json.dumps(args, ensure_ascii=False, allow_nan=False)
    with (journal.transaction() if db is None else nullcontext(db)) as connection:
        connection.execute(
            """INSERT INTO approvals (id, customer, kind, fingerprint, terms_json, args_json, state, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'open', ?)""",
            (approval_id, customer_id, kind, fingerprint(terms), terms_json, args_json, time() if now is None else now),
        )
    return approval_id


def _open_approval(db: Connection, approval_id: str, customer_id: str) -> Row:
    approval = db.execute(
        "SELECT customer, state, kind, fingerprint, terms_json, args_json, created_at FROM approvals WHERE id = ?",
        (approval_id,),
    ).fetchone()
    if approval is None:
        raise ApprovalRefused("unknown")
    if approval["customer"] != customer_id:
        raise ApprovalRefused("other_customer")
    if approval["state"] in ("used", "stale"):
        raise ApprovalRefused(approval["state"])
    return approval


def peek(
    journal: Journal, approval_id: str, customer_id: str, db: Connection | None = None,
) -> tuple[str, dict]:
    with (journal.transaction() if db is None else nullcontext(db)) as db:
        approval = _open_approval(db, approval_id, customer_id)
        return approval["kind"], json.loads(approval["args_json"])


def take(
    journal: Journal, approval_id: str, customer_id: str, current_fingerprint: str,
    db: Connection | None = None, *, now: float | None = None,
) -> tuple[str, dict]:
    with (journal.transaction() if db is None else nullcontext(db)) as connection:
        approval = _open_approval(connection, approval_id, customer_id)
        # The quote's own terms say how long it lasts, so the expiry checked is the one the customer saw.
        minutes = json.loads(approval["terms_json"]).get("approval_minutes", APPROVAL_MINUTES)
        # expires_at is the last instant accepted, as in Poppy.
        expired = (time() if now is None else now) - approval["created_at"] > minutes * 60
        if not expired and approval["fingerprint"] == current_fingerprint:
            connection.execute("UPDATE approvals SET state = 'used' WHERE id = ?", (approval_id,))
            return approval["kind"], json.loads(approval["args_json"])
        connection.execute("UPDATE approvals SET state = 'stale' WHERE id = ?", (approval_id,))

    # A caller supplying a transaction handles this refusal inside that transaction.
    raise ApprovalRefused("expired" if expired else "stale")
