import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Barrier
from time import sleep
from unittest.mock import patch

from actdesk.adapter import AdapterError
from actdesk.approvals import issue, take
from actdesk.desk import Desk
from actdesk.journal import Journal
from actdesk.settings import Settings
from actdesk.terms import fingerprint
from actdesk.testing.fake import FakeSystem


class DeskFixture(unittest.TestCase):
    def setUp(self):
        state_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.day = "2030-03-12"
        self.start = f"{self.day}T10:15:00+00:00"
        self.slot = {"service": "S1", "staff": "P1", "start": self.start}
        self.now = datetime.fromisoformat("2030-03-11T09:15:00+00:00").timestamp()
        self.clock = lambda: self.now
        self.service = {
            "id": "S1", "name": "Consultation", "minutes": 50,
            "price_cents": 8000, "currency": "USD", "staff": ["P1"],
        }
        self.settings = Settings(
            business_name="Test Studio", zone="Europe/Lisbon", services_wording={"S1": "First visit"},
            rules_text="Give us 24 hours' notice.", payment_text="Pay at the visit.",
            notice_minutes=1440, identity={"kind": "bearer_file"}, smtp=None,
            approval_routes=["relayed_yes"], request_id_meta_key=None, state_dir=str(state_dir),
            listen={"host": "127.0.0.1"}, adapter={}, extensions=None,
        )
        self.system = FakeSystem(
            [self.service], {"P1": ("09:00", "13:00"), "P2": ("09:00", "13:00")},
            self.settings.zone, self.clock,
        )
        self.c1, self.c2, self.c3 = [
            self.system.create_customer({"name": f"Customer {count}", "email": f"c{count}@example.test"})
            for count in range(1, 4)
        ]
        self.journal = Journal(state_dir)
        self.desk = Desk(self.system, self.settings, self.journal, self.clock)

    def quote(self, customer, **overrides):
        return self.desk.quote(customer, **{"service": "S1", "start": self.start, **overrides})

    def confirm(self, customer, quote, **kwargs):
        return self.desk.confirm(customer, quote["approval_id"], answer="yes", **kwargs)

    def replay_for_new_quote(self, customer, request_key):
        quote = self.quote(customer, start="2030-03-13T10:15:00+00:00")
        return self.confirm(customer, quote, request_key=request_key)

    def assert_nonbooking_replay(self, customer, request_key, status):
        replay = self.replay_for_new_quote(customer, request_key)
        self.assertEqual(replay["status"], status)
        self.assertIn("This request was already used for an earlier request. The new quote was not booked.",
                      replay["message"])
        self.assertNotIn("your earlier booking", replay["message"])


class DeskBookingTests(DeskFixture):
    def test_customer_price_display_in_quote_and_confirmation(self):
        for day, (currency, label) in enumerate((
            ("USD", "$80.00"), ("EUR", "€80.00"), ("GBP", "£80.00"),
            ("CAD", "CA$80.00"), ("XYZ", "80.00 XYZ"),
        ), 12):
            self.service["currency"] = currency
            quote = self.quote(self.c1, start=f"2030-03-{day}T10:15:00+00:00")
            self.assertEqual((quote["terms"]["total_cents"], quote["terms"]["currency"]), (8000, currency))
            booked = self.confirm(self.c1, quote)
            self.assertEqual(booked["status"], "booked")
            for reply, message in (("quote", quote["ask"]), ("confirm", booked["message"])):
                with self.subTest(currency=currency, reply=reply):
                    self.assertIn(label, message)

    def test_catalog_selectors_refuse_unknown_and_ambiguous_names(self):
        self.service.update(staff=["P1", "P2"], staff_names={"P1": "Alex", "P2": "ALEX"})
        self.system = FakeSystem(
            [self.service, {**self.service, "id": "S2", "name": "CONSULTATION"}],
            {"P1": ("09:00", "13:00"), "P2": ("09:00", "13:00")}, self.settings.zone, self.clock,
        )
        self.desk = Desk(self.system, self.settings, self.journal, self.clock)
        for service, staff, reason, choices in (
            ("Consult", None, "invalid_service", ("S1", "S2", "Consultation", "First visit")),
            ("Consultation", None, "invalid_service", ("S1", "S2", "Consultation")),
            ("S1", "Unknown", "invalid_staff", ("P1", "P2", "Alex")),
            ("S1", "alex", "invalid_staff", ("P1", "P2", "Alex")),
        ):
            for tool in ("availability", "quote"):
                with self.subTest(tool=tool, service=service, staff=staff):
                    try:
                        result = (self.desk.availability(self.c1, service, self.day, self.day, staff)
                                  if tool == "availability" else self.quote(self.c1, service=service, staff=staff))
                    except KeyError as error:
                        self.fail(f"Unknown selector reached slot lookup: {error}")
                    self.assertEqual((result.get("status"), result.get("reason")), ("refused", reason))
                    for choice in choices:
                        self.assertIn(choice, result["message"])
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_offerings_has_rules_and_payment(self):
        offerings = self.desk.offerings(self.c1)
        self.assertEqual(offerings["business_name"], "Test Studio")
        self.assertEqual(offerings["rules_text"], "Give us 24 hours' notice.")
        self.assertEqual(offerings["payment_text"], "Pay at the visit.")
        service, = offerings["services"]
        self.assertEqual((service["name"], service["price_cents"], service["minutes"]), ("First visit", 8000, 50))

    def test_quote_then_yes_books_once(self):
        before = self.desk.availability(self.c1, "S1", self.day, self.day)
        self.assertIn(self.start, [slot["start"] for slot in before["slots"]])
        quote = self.quote(self.c1)
        self.assertIn("Tuesday", quote["ask"])
        self.assertIn("80.00", quote["ask"])
        self.assertIn("Pay at the visit.", quote["ask"])
        self.assertEqual(quote["fingerprint"], fingerprint(quote["terms"]))
        self.assertEqual(self.system.customer_bookings("C1"), [])

        booked = self.confirm(self.c1, quote)
        self.assertEqual(booked["status"], "booked")
        reference = booked["reference"]
        self.assertEqual(self.confirm(self.c1, quote), booked)
        booking, = self.system.customer_bookings("C1")
        self.assertEqual(booking["reference"], reference)
        self.assertEqual(self.system.find_by_marker("act:" + quote["approval_id"] + ":1"), booking)
        self.assertEqual(self.desk.status(self.c1, reference)["booking"]["start"], self.start)
        self.assertEqual(self.desk.my_bookings(self.c1)["bookings"][0]["reference"], reference)

    def test_no_yes_no_write(self):
        quote = self.quote(self.c1)
        approval = quote["approval_id"]
        for answer in ("yesterday", "yes if it is free"):
            self.assertEqual(self.desk.confirm(self.c1, approval, answer)["reason"], "invalid_answer")
        self.assertEqual(self.desk.confirm(self.c2, approval, "no")["reason"], "approval_unknown")
        self.assertEqual(self.desk.confirm(self.c1, approval, "no")["status"], "declined")
        self.assertEqual(self.confirm(self.c1, quote)["reason"], "approval_used")
        with self.journal.transaction() as db:
            row = db.execute("SELECT detail_json FROM events WHERE kind = 'declined' ORDER BY id DESC").fetchone()
            self.assertEqual(json.loads(row[0])["approval_id"], approval)
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_quote_expires_at_10_minutes(self):
        quote = self.quote(self.c1)
        self.now += 601
        result = self.confirm(self.c1, quote, request_key="expired")
        self.assertEqual((result["status"], result["reason"]), ("refused", "quote_expired"))
        self.assertIn("10 minutes", quote["ask"])
        self.assertEqual(quote["terms"]["approval_minutes"], 10)
        self.assertNotEqual(result["quote"]["approval_id"], quote["approval_id"])
        self.assertFalse(self.desk.my_bookings(self.c1)["bookings"])
        self.assert_nonbooking_replay(self.c1, "expired", "refused")
        self.assertEqual(self.confirm(self.c1, result["quote"])["status"], "booked")

    def test_failed_requote_keeps_the_refusal_on_first_confirm_and_retry(self):
        for status in ("terms_changed", "quote_expired"):
            with self.subTest(status=status):
                quote = self.quote(self.c1)
                if status == "terms_changed":
                    self.service["price_cents"] += 1000
                else:
                    self.now += 601

                for skip in (1, 0):
                    self.system.fail_next("services", "unavailable", skip=skip)
                    result = self.confirm(self.c1, quote)
                    self.assertEqual(result.get("reason", result["status"]), status)
                    self.assertTrue(result["message"])
                    self.assertNotIn("quote", result)
                    self.assertEqual(self.system.customer_bookings("C1"), [])

                self.assertIn("approval_id", self.confirm(self.c1, quote)["quote"])

    def test_ask_uses_staff_name(self):
        self.service["staff_names"] = {"P1": "Morgan"}
        ask = self.quote(self.c1)["ask"]
        self.assertIn("Morgan", ask)
        self.assertNotIn("P1", ask)

    def test_availability_uses_at_most_seven_days(self):
        with patch.object(self.system, "open_times", return_value=[]) as lookup:
            self.desk.availability(self.c1, "S1", self.day, "2030-07-19")
        days = lookup.call_args.args[2]
        self.assertEqual((len(days), days[0], days[-1]), (7, self.day, "2030-03-18"))

    def test_pending_without_marker_closes_and_offers_fresh_quote(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable")
        pending = self.confirm(self.c1, quote, request_key="missing-marker")
        self.assertEqual(pending["status"], "pending")
        self.assertTrue(pending["message"])
        self.now += 119
        retry = self.confirm(self.c1, quote)
        self.assertEqual(retry["status"], "pending")
        self.assertNotIn("quote", retry)
        with self.subTest(replayed_status="pending"):
            self.assert_nonbooking_replay(self.c1, "missing-marker", "pending")
        self.now += 1
        result = self.confirm(self.c1, quote)
        self.assertEqual(result["status"], "not_booked")
        self.assertTrue(result["message"])
        self.assertNotEqual(quote["approval_id"], result["quote"]["approval_id"])
        self.service["price_cents"] = 9000
        retry = self.confirm(self.c1, quote)
        self.assertEqual(retry["status"], "not_booked")
        self.assertNotEqual(retry["quote"]["approval_id"], result["quote"]["approval_id"])
        self.assertEqual(retry["quote"]["terms"]["total_cents"], 9000)
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM writes").fetchone()[0], "failed")
            self.assertIsNotNone(db.execute("SELECT 1 FROM events WHERE kind = 'not_booked'").fetchone())
        with self.subTest(replayed_status="not_booked"):
            self.assert_nonbooking_replay(self.c1, "missing-marker", "not_booked")

    def test_double_timeout_extends_the_pending_window_past_two_minutes(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable")
        with patch.object(self.system, "timeout_seconds", 75, create=True):
            self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
            self.now += 149
            self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
            self.now += 1
            self.assertEqual(self.confirm(self.c1, quote)["status"], "not_booked")

    def test_pending_result_does_not_share_mutable_state_with_caller(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable")
        for _ in range(2):
            result = self.confirm(self.c1, quote)
            expected = result.copy()
            with patch.dict(result, message="Caller edit"):
                self.assertEqual(self.confirm(self.c1, quote), expected)

    def test_busy_after_approval_take_leaves_same_approval_and_request_key_reusable(self):
        for method, hour in (("open_times", "10"), ("book", "11")):
            with self.subTest(method=method):
                quote = self.quote(self.c1, start=f"{self.day}T{hour}:15:00+00:00")
                self.system.fail_next(method, "busy")
                request = {"request_key": method}
                result = self.confirm(self.c1, quote, **request)
                self.assertEqual((result["status"], result["reason"], result["retry_after"]), ("refused", "busy", 1))
                with self.journal.transaction() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM writes WHERE request_key = ?", (method,)).fetchone())
                    self.assertEqual(db.execute("SELECT state FROM approvals WHERE id = ?",
                                                (quote["approval_id"],)).fetchone()[0], "open")
                booked = self.confirm(self.c1, quote, **request)
                self.assertEqual(booked["status"], "booked")
                self.assertEqual(self.confirm(self.c1, quote, **request), booked)
        self.assertEqual(len(self.system.customer_bookings("C1")), 2)

    def test_busy_after_native_dispatch_keeps_write_and_retry_hint(self):
        quote = self.quote(self.c1)
        on_send = lambda: None

        @contextmanager
        def write_scope(callback):
            nonlocal on_send
            on_send = callback
            yield

        def busy_after_send(*args):
            on_send()
            raise AdapterError("busy", retry_after=7)

        with patch.object(self.system, "write_scope", write_scope, create=True), \
                patch.object(self.system, "book", side_effect=busy_after_send) as book:
            result = self.confirm(self.c1, quote)
            self.assertEqual((result["status"], result["reason"], result["retry_after"]), ("refused", "busy", 7))
            self.assertEqual(self.confirm(self.c1, quote), result)
            self.assertEqual(book.call_count, 1)

    def test_failed_lookups_stay_pending_and_escalate_at_ten_minutes(self):
        self.desk.settings = replace(self.settings, quote_expiry_minutes=30)
        quote = self.quote(self.c1)
        self.now += 1200  # The pending timer starts with the write, not the quote.
        self.system.fail_next("book", "unavailable")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.system.timeout_seconds = 20
        for elapsed, staff_check in [(39, False), (1, False), (559, False), (1, True)]:
            self.now += elapsed
            self.system.fail_next("find_by_marker", "unavailable")
            result = self.confirm(self.c1, quote)
            self.assertEqual(result["status"], "pending")
            self.assertEqual("staff should check" in result["message"].lower(), staff_check)
            self.assertNotIn("quote", result)
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM writes").fetchone()[0], "pending")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "not_booked")

    def test_lost_reply_and_late_marker_read_failure_do_not_requote(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable", after_write=True)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.now += 121
        self.system.fail_next("find_by_marker", "unavailable")

        retry = self.confirm(self.c1, quote)

        self.assertEqual(retry["status"], "pending")
        self.assertNotIn("quote", retry)
        saved, = self.system.customer_bookings("C1")
        self.assertEqual(self.confirm(self.c1, quote)["reference"], saved["reference"])

    def test_marker_found_with_late_readback_failure_stays_pending(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable", after_write=True)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.now += 121
        self.system.fail_next("get", "unavailable")

        retry = self.confirm(self.c1, quote)

        self.assertEqual(retry["status"], "pending")
        self.assertNotIn("quote", retry)
        saved, = self.system.customer_bookings("C1")
        self.assertEqual(self.confirm(self.c1, quote)["reference"], saved["reference"])

    def test_party_cancellation_failure_after_pending_window_still_reconciles(self):
        self.service["staff"] = ["P1", "P2"]
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "conflict", skip=1)
        self.system.fail_next("cancel", "unavailable")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.now += 121
        self.system.fail_next("cancel", "unavailable")

        retry = self.confirm(self.c1, quote)

        self.assertEqual(retry["status"], "pending")
        self.assertNotIn("quote", retry)
        member, = self.system.customer_bookings("C1")
        self.assertTrue(member["live"])
        self.assertEqual(self.confirm(self.c1, quote)["status"], "party_unavailable")
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_other_readback_error_is_recorded_after_write(self):
        quote = self.quote(self.c1)
        self.system.fail_next("get", "rejected")
        self.assertIn(self.confirm(self.c1, quote)["status"], ("pending", "clash"))
        self.assertEqual(len(self.system.customer_bookings("C1")), 1)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")

    def test_budget_delay_does_not_consume_the_pending_window(self):
        quote = self.quote(self.c1)

        def slow_send(*args):
            self.now += 121
            raise AdapterError("unavailable")

        with patch.object(self.system, "book", side_effect=slow_send) as book:
            self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
            self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
            self.assertEqual(book.call_count, 1)

    def test_native_send_after_budget_wait_survives_a_lost_process(self):
        quote = self.quote(self.c1)
        on_send = lambda: None

        @contextmanager
        def write_scope(callback):
            nonlocal on_send
            on_send = callback
            try:
                yield
            finally:
                on_send = lambda: None

        def lose_process_after_send(*args):
            self.now += 121
            on_send()
            raise SystemExit

        with patch.object(self.system, "write_scope", write_scope, create=True), \
                patch.object(self.system, "book", side_effect=lose_process_after_send):
            with self.assertRaises(SystemExit):
                self.confirm(self.c1, quote)

        self.desk = Desk(self.system, self.settings, Journal(self.journal.path.parent), self.clock)
        self.now += 119
        result = self.confirm(self.c1, quote)
        self.assertEqual(result["status"], "pending")
        self.assertNotIn("quote", result)
        self.now += 1
        self.assertEqual(self.confirm(self.c1, quote)["status"], "not_booked")

    def test_not_found_is_private(self):
        self.system.fail_next("get", "not_found")
        self.assertEqual(self.desk.status(self.c1, "unknown")["reason"], "not_yours")
        self.system.fail_next("get", "not_found")
        self.assertEqual(self.desk.quote(self.c1, "cancel", reference="unknown")["reason"], "not_yours")

    def test_price_change_requires_fresh_yes(self):
        quote = self.quote(self.c1)
        self.service["price_cents"] = 9000

        response = self.confirm(self.c1, quote, request_key="old-price")

        self.assertEqual(response["status"], "terms_changed")
        self.assertEqual(response["quote"]["terms"]["total_cents"], 9000)
        self.assert_nonbooking_replay(self.c1, "old-price", "terms_changed")
        self.assertEqual(self.system.customer_bookings("C1"), [])
        self.assertEqual(self.confirm(self.c1, quote)["quote"]["terms"], response["quote"]["terms"])
        self.service["price_cents"] = 12000
        current = self.confirm(self.c1, quote)
        self.assertEqual(current["quote"]["terms"]["total_cents"], 12000)
        self.assertEqual(self.confirm(self.c1, current["quote"])["status"], "booked")

    def test_same_request_key_labels_the_earlier_booking(self):
        first_quote = self.quote(self.c1)
        first = self.confirm(self.c1, first_quote, request_key="first-request")
        different_time = self.quote(self.c1, start=f"{self.day}T11:15:00+00:00")
        retry = self.confirm(self.c1, different_time, request_key="first-request")

        self.assertEqual(retry, {
            **first, "message": first["message"] + " This request was already used for your earlier booking."
            " The new quote was not booked.",
        })
        self.assertEqual(self.confirm(self.c1, first_quote, request_key="first-request"), first)
        self.assertEqual(len(self.system.customer_bookings("C1")), 1)

    def test_request_key_takes_precedence_over_another_recorded_approval(self):
        quote_a = self.quote(self.c1)
        result_a = self.confirm(self.c1, quote_a, request_key="K1")
        quote_b = self.quote(self.c1, start=f"{self.day}T11:15:00+00:00")
        result_b = self.confirm(self.c1, quote_b, request_key="K2")

        self.assertEqual(result_a["status"], "booked")
        self.assertEqual(result_b["status"], "booked")
        self.assertNotEqual(result_a["reference"], result_b["reference"])
        self.assertEqual(self.confirm(self.c1, quote_a, request_key="K2"), {
            **result_b, "message": result_b["message"] + " This request was already used for your earlier booking."
            " The new quote was not booked.",
        })
        self.assertEqual(len(self.system.customer_bookings("C1")), 2)

    def test_same_request_key_isolated_between_customers(self):
        first = self.confirm(self.c1, self.quote(self.c1), request_key="shared-key")
        other_time = self.quote(self.c2, start=f"{self.day}T11:15:00+00:00")
        second = self.confirm(self.c2, other_time, request_key="shared-key")

        self.assertEqual((first["status"], second["status"]), ("booked", "booked"))
        self.assertNotEqual(first["reference"], second["reference"])
        self.assertEqual(self.confirm(self.c2, other_time, request_key="shared-key"), second)

    def test_lost_reply_reconciles_without_second_write(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable", after_write=True)
        with patch.object(self.system, "book", wraps=self.system.book) as book:
            self.assertEqual(self.confirm(self.c1, quote, request_key="lost")["status"], "pending")
            # A new desk instance can recover the persisted write.
            self.desk = Desk(self.system, self.settings, Journal(self.journal.path.parent), self.clock)
            result = self.desk.confirm(self.c1, "request-key-alone", "yes", request_key="lost")
            self.assertEqual(book.call_count, 1)

        saved, = self.system.customer_bookings("C1")
        self.assertEqual(result["reference"], saved["reference"])
        self.assertEqual(result["status"], "booked")
        original = self.confirm(self.c1, quote)
        self.assertEqual(result, {
            **original, "message": original["message"] + " This request was already used for your earlier booking."
            " The new quote was not booked.",
        })

    def test_lost_marker_with_matching_native_booking_stays_pending(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable", after_write=True)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        saved, = self.system.customer_bookings("C1")
        del self.system._markers[saved["reference"]]  # Staff edited the native booking notes.

        for elapsed in (0, 601):
            with self.subTest(elapsed=elapsed):
                self.now += elapsed
                result = self.confirm(self.c1, quote)
                self.assertEqual(result["status"], "pending")
                self.assertEqual(result["reference"], saved["reference"])
                self.assertIsNone(result["booking_id"])
                self.assertEqual(result["message"], f'Staff should check whether booking ID {saved["reference"]} matches.')
                self.assertNotIn("quote", result)
        self.assertEqual(self.system.customer_bookings("C1"), [saved])
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM writes").fetchone()[0], "pending")

    def test_absent_marker_with_same_time_and_service_under_other_staff_stays_pending(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.system.add_booking(self.slot, "C2")
        saved = self.system.add_booking({**self.slot, "start": f"{self.day}T15:45:00+05:30", "staff": "P2"}, "C1")
        self.now += 120

        result = self.confirm(self.c1, quote)

        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["reference"], saved["reference"])
        self.assertIn(saved["reference"], result["message"])
        self.assertNotIn("quote", result)
        self.assertEqual(self.system.customer_bookings("C1"), [saved])

    def test_lost_marker_ignores_other_times_services_customers_and_inactive_bookings(self):
        quote = self.quote(self.c1)
        self.system.fail_next("book", "unavailable")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.now += 120
        self.system._services["S2"] = {**self.service, "id": "S2"}
        for change in ({"start": f"{self.day}T10:30:00+00:00"}, {"service": "S2"}):
            self.system.add_booking({**self.slot, **change}, "C1")
        other = self.system.add_booking(self.slot, "C2")
        inactive = self.system.add_booking(self.slot, "C1")
        self.system.faults.add("cancel_by_status")
        self.system.cancel(inactive["reference"])
        with patch.object(self.system, "customer_bookings", return_value=[
            *self.system.customer_bookings("C1"), other, {**inactive, "live": False},
        ]):
            self.assertEqual(self.confirm(self.c1, quote)["status"], "not_booked")

    def test_concurrent_confirms_one_booking(self):
        quotes = [self.quote(customer) for customer in (self.c1, self.c2)]
        self.system.faults.add("no_conflict_guard")
        real_book = self.system.book

        def slow_book(*args):
            sleep(0.15)
            return real_book(*args)

        gate = Barrier(2, timeout=3)

        def confirm(item):
            customer, quote = item
            gate.wait()
            return self.confirm(customer, quote)

        with patch.object(self.system, "book", side_effect=slow_book), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm, zip((self.c1, self.c2), quotes)))
        self.assertCountEqual([result["status"] for result in results], ["booked", "refused"])
        refused = next(result for result in results if result["status"] == "refused")
        self.assertEqual(refused["reason"], "slot_taken")
        self.assertIn("That time was just taken", refused["message"])
        self.assertNotEqual(refused["quote"]["terms"]["start"], self.start)
        self.assertEqual(sum(len(self.system.customer_bookings(c)) for c in ("C1", "C2")), 1)

    def test_slot_taken_out_of_band_refuses(self):
        quote = self.quote(self.c1)
        self.system.add_booking(self.slot, "C2")
        self.system.faults.add("no_conflict_guard")

        refused = self.confirm(self.c1, quote, request_key="slot-taken")

        self.assertEqual(refused["reason"], "slot_taken")
        self.assertNotEqual(refused["quote"]["terms"]["start"], self.start)
        self.assert_nonbooking_replay(self.c1, "slot-taken", "refused")
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_readback_mismatch_reported(self):
        quote = self.quote(self.c1)
        real_get = self.system.get

        def incorrect_customer(reference):
            return {**real_get(reference), "customer": "C2"}

        with patch.object(self.system, "get", side_effect=incorrect_customer):
            result = self.confirm(self.c1, quote, request_key="readback-mismatch")
        self.assertEqual(result["status"], "clash")
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("SELECT kind FROM events ORDER BY id DESC").fetchone()[0], "clash")
        self.assert_nonbooking_replay(self.c1, "readback-mismatch", "clash")

    def test_unknown_and_other_customer_approvals_look_the_same(self):
        quote = self.quote(self.c1)
        unknown = self.desk.confirm(self.c2, "unknown", "yes")
        other = self.confirm(self.c2, quote)

        self.assertEqual((unknown["status"], unknown["reason"], unknown["reference"]),
                         ("refused", "approval_unknown", None))
        self.assertEqual(other, unknown)
        self.assertEqual(self.system.customer_bookings("C2"), [])
        with self.journal.transaction() as db:
            self.assertIn("other_customer", db.execute("SELECT detail_json FROM events ORDER BY id DESC").fetchone()[0])
        self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")

    def test_used_approval_without_a_journaled_write_cannot_book(self):
        terms = {"total_cents": 8000}
        approval = issue(self.journal, "C1", "book", terms, {})
        take(self.journal, approval, "C1", fingerprint(terms))

        self.assertEqual(self.desk.confirm(self.c1, approval, "yes")["reason"], "approval_used")
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_pending_row_is_committed_before_native_write(self):
        quote = self.quote(self.c1)
        real_book = self.system.book

        def check_pending(slot, customer, marker):
            db = sqlite3.connect(self.journal.path, timeout=0)
            try:
                # The adapter can acquire the writer lock while this write is in flight.
                db.execute("BEGIN IMMEDIATE")
                state = db.execute("SELECT state FROM writes WHERE approval_id = ?", (quote["approval_id"],)).fetchone()
                self.assertEqual(state, ("pending",))
            finally:
                db.close()
            return real_book(slot, customer, marker)

        with patch.object(self.system, "book", side_effect=check_pending):
            self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")
