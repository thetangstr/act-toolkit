import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from actdesk.approvals import ApprovalRefused, issue, take
from actdesk.journal import Journal
from actdesk.terms import fingerprint


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        state_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.journal = Journal(state_dir)
        self.customer = "C1"
        self.terms = {"service_name": "Private consultation", "total_cents": 8000}
        self.args = {"service": "S1", "start": "2030-03-12T10:15:00+00:00"}
        self.fingerprint = fingerprint(self.terms)
        self.approval = issue(self.journal, self.customer, "book", self.terms, self.args)

    def test_take_once(self):
        self.assertEqual(
            take(self.journal, self.approval, self.customer, self.fingerprint), ("book", self.args)
        )
        with self.assertRaises(ApprovalRefused) as caught:
            take(self.journal, self.approval, self.customer, self.fingerprint)
        self.assertEqual(caught.exception.reason, "used")

    def test_approval_of_other_customer_refused(self):
        with self.assertRaises(ApprovalRefused) as caught:
            take(self.journal, self.approval, "C2", self.fingerprint)
        self.assertEqual(caught.exception.reason, "other_customer")
        self.assertEqual(str(caught.exception), "other_customer")
        self.assertEqual(
            take(self.journal, self.approval, self.customer, self.fingerprint), ("book", self.args)
        )

    def test_stale_on_fingerprint_change(self):
        changed = fingerprint({**self.terms, "total_cents": 9000})

        for candidate in (changed, self.fingerprint):
            with self.assertRaises(ApprovalRefused) as caught:
                take(self.journal, self.approval, self.customer, candidate)
            self.assertEqual(caught.exception.reason, "stale")

    def test_unknown_refused(self):
        with self.assertRaises(ApprovalRefused) as caught:
            take(self.journal, "missing", self.customer, self.fingerprint)
        self.assertEqual(caught.exception.reason, "unknown")

    def test_events_append_only(self):
        self.journal.append_event(self.customer, "book", "B1", {"staff": "P1"})
        self.journal.append_event(self.customer, "cancel", "B1", {})

        with self.journal.transaction() as db:
            rows = db.execute("SELECT id, kind, reference FROM events ORDER BY id").fetchall()
        self.assertEqual([tuple(row) for row in rows], [(1, "book", "B1"), (2, "cancel", "B1")])
        self.assertFalse(hasattr(self.journal, "update_event"))
        self.assertFalse(hasattr(self.journal, "delete_event"))

        for statement in (
            "UPDATE events SET kind = 'other'",
            "DELETE FROM events",
            "INSERT OR REPLACE INTO events VALUES (1, 0, 'C2', 'other', NULL, '{}')",
        ):
            with self.assertRaises(sqlite3.IntegrityError), self.journal.transaction() as db:
                db.execute(statement)

    def test_peek_checks_owner_and_state_without_consuming(self):
        from actdesk.approvals import peek

        for approval, customer, reason in (
            ("missing", self.customer, "unknown"), (self.approval, "C2", "other_customer"),
        ):
            with self.assertRaises(ApprovalRefused) as caught:
                peek(self.journal, approval, customer)
            self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(peek(self.journal, self.approval, self.customer), ("book", self.args))
        take(self.journal, self.approval, self.customer, self.fingerprint)
        with self.assertRaisesRegex(ApprovalRefused, "^used$"):
            peek(self.journal, self.approval, self.customer)
        stale = issue(self.journal, self.customer, "book", self.terms, self.args)
        with self.assertRaisesRegex(ApprovalRefused, "^stale$"):
            take(self.journal, stale, self.customer, "changed")
        with self.assertRaisesRegex(ApprovalRefused, "^stale$"):
            peek(self.journal, stale, self.customer)

    def test_concurrent_take_has_one_success(self):
        gate = Barrier(8, timeout=3)

        def claim(_):
            gate.wait()
            try:
                return take(self.journal, self.approval, self.customer, self.fingerprint)
            except ApprovalRefused as error:
                return error.reason

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(claim, range(8)))
        self.assertEqual(outcomes.count(("book", self.args)), 1)
        self.assertEqual(outcomes.count("used"), 7)

    def test_operations_share_and_roll_back_the_callers_transaction(self):
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.journal.transaction() as db:
            other = issue(self.journal, self.customer, "book", self.terms, self.args, db=db)
            take(self.journal, self.approval, self.customer, self.fingerprint, db=db)
            self.journal.append_event(self.customer, "book", "B1", {}, db=db)
            raise RuntimeError("rollback")
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 0)
        with self.assertRaisesRegex(ApprovalRefused, "^unknown$"):
            take(self.journal, other, self.customer, self.fingerprint)
        self.assertEqual(take(self.journal, self.approval, self.customer, self.fingerprint), ("book", self.args))

    def test_stale_state_persists_in_the_callers_transaction(self):
        with self.journal.transaction() as db:
            with self.assertRaisesRegex(ApprovalRefused, "^stale$"):
                take(self.journal, self.approval, self.customer, "changed", db=db)
            self.journal.append_event(self.customer, "stale", None, {}, db=db)
        with self.assertRaisesRegex(ApprovalRefused, "^stale$"):
            take(self.journal, self.approval, self.customer, self.fingerprint)

    def test_request_keys_are_scoped_to_the_customer(self):
        second = issue(self.journal, "C2", "book", self.terms, self.args)
        with self.journal.transaction() as db:
            for customer, approval, result in (("C1", self.approval, "B1"), ("C2", second, "B2")):
                db.execute(
                    """INSERT INTO writes (customer, request_key, approval_id, result_json, state)
                       VALUES (?, 'same', ?, ?, 'done')""",
                    (customer, approval, result),
                )
            rows = db.execute("SELECT customer, result_json FROM writes ORDER BY customer").fetchall()
            self.assertEqual([tuple(row) for row in rows], [("C1", "B1"), ("C2", "B2")])

    def test_journal_waits_30_seconds_for_a_busy_writer(self):
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 30000)
