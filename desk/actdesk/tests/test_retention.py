"""Journal retention, as the project decided on 2026-12-07: codes, texts and rate-limit rows go 24 hours after they expire,
refusal and funnel events after 90 days, and booking events stay."""

import json
import sqlite3
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from unittest import mock

from actdesk.funnel import funnel
from actdesk.journal import Journal
from actdesk.links import revoke
from actdesk.tests.test_guest import PHONE, GuestFixture, assertion, session


DAY = 86400


class RetentionTests(GuestFixture):
    def setUp(self):
        super().setUp()
        self.settings = replace(self.settings, customers="create", request_id_meta_key="example/request_id")
        self.t0 = self.now

    def rows(self, table):
        with Journal(self.state_dir).transaction() as db:
            return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def events(self):
        with Journal(self.state_dir).transaction() as db:
            return Counter(row[0] for row in db.execute("SELECT kind FROM events"))

    def restart(self, at):
        """A desk started at this instant purges once at start."""
        self.now = at
        self.start_http()

    def verify(self):
        """Stands in for a claim (G1: a change or cancel needs a verified binding) without adding claim events."""
        with Journal(self.state_dir).transaction() as db:
            db.execute("UPDATE guests SET verified = 1")

    def book(self, start=None, request_id=None):
        quote = self.tool("quote", {"service": "S1", "start": start or self.start, "name": "Kim", "email": "k@example.test"})
        return quote, self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"}, request_id)

    def test_each_purged_kind_goes_at_its_limit_and_not_before(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        self.assertEqual(self.book()[1]["status"], "booked")
        declined = self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00"})
        self.assertEqual(self.tool("confirm", {"approval_id": declined["approval_id"], "answer": "no"})["status"],
                         "declined")
        self.assertEqual(self.tool("confirm", {"approval_id": "unknown", "answer": "yes"})["reason"],
                         "approval_unknown")
        self.as_poppy(session("claimer"))
        self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": self.wrong(self.code_for(PHONE))})["reason"],
                         "claim_invalid")
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": self.code_for(PHONE)})["status"], "claimed")
        self.as_poppy(session("keeper"))
        late = self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00"})
        self.now += 601
        self.assertEqual(self.tool("confirm", {"approval_id": late["approval_id"], "answer": "yes"})["reason"],
                         "quote_expired")
        everything = self.events()
        self.assertEqual(everything, Counter(quoted=4, approved=1, booked=1, declined=1, approval_refused=1,
                                             claim_started=1, claim_refused=1, claimed=1, quote_expired=1))
        # hits: an enrolment, then a code and a miss on both the number's and the customer's key (G6), and the text
        self.assertEqual((self.rows("outbox"), self.rows("hits"), self.rows("claims")), (1, 6, 1))

        # Texts and rate-limit rows: 24 hours after they were written.
        self.restart(self.t0 + DAY - 1)
        self.assertEqual((self.rows("outbox"), self.rows("hits"), self.rows("claims")), (1, 6, 1))
        self.restart(self.t0 + DAY)
        self.assertEqual((self.rows("outbox"), self.rows("hits"), self.rows("claims")), (0, 0, 1))
        # Codes: 24 hours after they expire, used or not.
        self.restart(self.t0 + 600 + DAY - 1)
        self.assertEqual(self.rows("claims"), 1)
        self.restart(self.t0 + 600 + DAY)
        self.assertEqual(self.rows("claims"), 0)
        # Refusal, funnel and claim events: 90 days. Booking events stay.
        self.restart(self.t0 + 90 * DAY - 1)
        self.assertEqual(self.events(), everything)
        self.restart(self.t0 + 90 * DAY)
        self.assertEqual(self.events(), Counter(booked=1, quote_expired=1, quoted=1))  # both at t0 + 601
        self.restart(self.t0 + 601 + 90 * DAY)
        self.assertEqual(self.events(), Counter(booked=1))

    def test_a_lock_in_force_survives_the_purge(self):
        self.start_http()
        self.as_poppy(session("guesser"))
        for wrong in (5, 4, 1):
            self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
            code = self.code_for(PHONE)
            for _ in range(wrong):
                self.tool("claim_finish", {"phone": PHONE, "code": self.wrong(code)})
            self.now += 601 if wrong > 1 else 0
        locked_at = self.now
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": code})["reason"], "claim_locked")
        self.assertEqual(len(self.outbox()), 3)

        self.now = locked_at + DAY - 1
        held = self.tool("claim_start", {"phone": PHONE})
        self.assertEqual((held.get("reason"), held.get("retry_after")), ("claim_locked", 1))
        self.assertEqual(len(self.outbox()), 1)  # the purge ran: only the text sent when the lock began is left
        self.now = locked_at + DAY
        self.assertEqual(self.claim()["status"], "claimed")

    def test_booking_events_400_days_old_survive(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        moved = self.book()[1]["reference"]
        self.verify()
        change = self.tool("quote", {"kind": "change", "reference": moved, "start": f"{self.day}T11:15:00+00:00"})
        self.assertEqual(self.tool("confirm", {"approval_id": change["approval_id"], "answer": "yes"})["status"],
                         "changed")
        gone = self.book("2030-03-13T10:15:00+00:00")[1]["reference"]
        cancel = self.tool("quote", {"kind": "cancel", "reference": gone})
        self.assertEqual(self.tool("confirm", {"approval_id": cancel["approval_id"], "answer": "yes"})["status"],
                         "cancelled")

        self.now = self.t0 + 400 * DAY
        self.assertEqual(self.tool("status", {"reference": moved})["status"], "booked")
        self.assertEqual(self.events(), Counter(booked=2, changed=1, cancelled=1))
        cancelled = self.tool("status", {"reference": gone})
        self.assertEqual((cancelled["status"], cancelled["cancelled_at"]), ("cancelled", self.t0))
        for statement in ("DELETE FROM events", "DELETE FROM events WHERE kind = 'booked'",
                          "UPDATE events SET at = 0 WHERE kind = 'cancelled'"):
            with self.assertRaises(sqlite3.IntegrityError), Journal(self.state_dir).transaction() as db:
                db.execute(statement)

    def test_confirm_replay_returns_the_original_result_after_a_full_purge(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        quote, booked = self.book(request_id="request-1")
        self.assertEqual(booked["status"], "booked")
        self.as_poppy(session("claimer"))
        self.assertEqual(self.claim()["status"], "claimed")

        self.now = self.t0 + 400 * DAY
        self.as_poppy(session("keeper"))
        replay = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"}, "request-1")
        self.assertEqual(replay, booked)
        self.assertEqual((self.rows("outbox"), self.rows("hits"), self.rows("claims")), (0, 0, 0))
        self.assertEqual(self.events(), Counter(booked=1))
        self.assertEqual(self.tool("my_bookings")["bookings"][0]["reference"], booked["reference"])

    def test_the_funnel_counts_only_what_remains(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        self.book()
        self.now = self.t0 + 50 * DAY
        self.tool("confirm", {"approval_id": "unknown", "answer": "yes"})
        counts = dict.fromkeys(("quoted", "approved", "booked", "refused", "expired", "orphaned"), 0)
        self.assertEqual(funnel(self.state_dir)["poppy"], {**counts, "quoted": 1, "approved": 1, "booked": 1,
                                                           "refused": 1})
        self.now = self.t0 + 90 * DAY
        self.tool("offerings")
        self.assertEqual(funnel(self.state_dir)["poppy"], {**counts, "booked": 1, "refused": 1})

    def test_the_purge_runs_at_most_once_an_hour(self):
        self.start_http()
        self.as_poppy(session("claimer"))
        self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
        purged = self.t0 + DAY - 1
        for at, left in ((purged, 1), (purged + 1, 1), (purged + 3599, 1), (purged + 3600, 0)):
            self.now = at
            self.tool("offerings")
            self.assertEqual(len(self.outbox()), left, at - purged)

    def test_kept_bookings_record_who_approved_them(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        quote = self.tool("quote", {"service": "S1", "start": self.start, "name": "Kim", "email": "k@example.test"})
        booked = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes", "approved_by": "user"})
        self.verify()
        change = self.tool("quote", {"kind": "change", "reference": booked["reference"],
                                     "start": f"{self.day}T11:15:00+00:00"})
        changed = self.tool("confirm", {"approval_id": change["approval_id"], "answer": "yes", "approved_by": "agent"})
        cancel = self.tool("quote", {"kind": "cancel", "reference": booked["reference"]})
        self.assertEqual(self.tool("confirm", {"approval_id": cancel["approval_id"], "answer": "yes"})["status"],
                         "cancelled")
        self.assertNotIn("approved_by", booked)
        self.assertNotIn("approved_by", changed)

        self.restart(self.t0 + 400 * DAY)
        with Journal(self.state_dir).transaction() as db:
            kept = [(row[0], json.loads(row[1]).get("approved_by"))
                    for row in db.execute("SELECT kind, detail_json FROM events ORDER BY id")]
        self.assertEqual(kept, [("booked", "person"), ("changed", "agent"), ("cancelled", "unknown")])

    def test_approvals_never_confirmed_go_at_90_days(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        kept, booked = self.book()
        declined = self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00"})
        self.assertEqual(self.tool("confirm", {"approval_id": declined["approval_id"], "answer": "no"})["status"],
                         "declined")
        lapsed = self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00"})
        self.assertEqual(self.rows("approvals"), 3)

        self.restart(self.t0 + 90 * DAY - 1)
        self.assertEqual(self.rows("approvals"), 3)
        self.restart(self.t0 + 90 * DAY)
        with Journal(self.state_dir).transaction() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT id FROM approvals")], [kept["approval_id"]])
        # A purged approval answers as an unknown one.
        for approval in (declined, lapsed):
            for answer in ("yes", "no"):
                self.assertEqual(self.tool("confirm", {"approval_id": approval["approval_id"], "answer": answer})
                                 ["reason"], "approval_unknown")
        self.assertEqual(self.tool("confirm", {"approval_id": kept["approval_id"], "answer": "yes"}), booked)

    def test_a_failed_purge_serves_the_call_and_tries_again(self):
        self.start_http()
        self.as_poppy(session("claimer"))
        self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
        self.now = self.t0 + 2 * DAY
        failing = mock.patch.object(Journal, "purge", side_effect=sqlite3.OperationalError("database is locked"))
        with failing, self.assertLogs("actdesk.server", "ERROR") as logged:
            self.assertIn("services", self.tool("offerings"))
        self.assertIn("database is locked", "\n".join(logged.output))
        self.assertEqual(len(self.outbox()), 1)
        self.now += 1
        self.tool("offerings")
        self.assertEqual(len(self.outbox()), 0)

    def test_request_keys_are_stored_hashed_and_still_replay(self):
        self.start_http()
        self.as_poppy(session("keeper"))
        quote, booked = self.book(request_id="request-secret-1")
        with Journal(self.state_dir).transaction() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT request_key FROM writes")],
                             [sha256(b"request-secret-1").hexdigest()])
        self.assertNotIn(b"request-secret-1", (self.state_dir / "desk.sqlite3").read_bytes())
        self.assertEqual(self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"},
                                   "request-secret-1"), booked)
        # The key alone finds the earlier booking: a new quote under the same key is not booked.
        other = self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00"})
        retry = self.tool("confirm", {"approval_id": other["approval_id"], "answer": "yes"}, "request-secret-1")
        self.assertEqual((retry["status"], retry["reference"]), ("booked", booked["reference"]))
        self.assertIn("already used for your earlier booking", retry["message"])

    def test_revocations_from_a_customer_or_the_business_go_at_90_days(self):
        """G2 journals links_revoked for sign_out_others and for an operator revoke; both are funnel events."""
        self.start_http()
        self.as_poppy(session("keeper"))
        self.assertEqual(self.claim()["status"], "claimed")
        self.as_poppy(session("other"))
        self.now += 3600  # past the backoff between codes for one number
        self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
        finished = self.tool("claim_finish", {"phone": PHONE, "code": self.code_for(PHONE), "sign_out_others": True})
        self.assertEqual(finished["signed_out_others"], 1)
        revoke(Journal(self.state_dir, self.clock), self.phoebe["id"])
        self.assertEqual(self.events()["links_revoked"], 2)

        self.restart(self.t0 + 3600 + 90 * DAY - 1)
        self.assertEqual(self.events()["links_revoked"], 2)
        self.restart(self.t0 + 3600 + 90 * DAY)
        self.assertEqual(self.events()["links_revoked"], 0)

    def test_front_door_jtis_go_once_their_assertion_expires(self):
        """G3b keeps each assertion's jti hash until its exp, so a replay is refused; the purge then drops it."""
        self.start_http()
        exp = int(self.now) + 60
        self.headers, self.poppy_user = {"ACT-Door-Assertion": assertion(self.secret, "door-ref", now=self.now)}, None
        self.tool("offerings")
        self.assertEqual(self.rows("door_jtis"), 1)
        self.restart(exp - 1)
        self.assertEqual(self.rows("door_jtis"), 1)
        self.restart(exp)
        self.assertEqual(self.rows("door_jtis"), 0)
