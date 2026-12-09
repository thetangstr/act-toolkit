import json
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch

from actdesk.adapter import AdapterError
from actdesk.tests.test_desk_book import DeskFixture


class DeskChangeTests(DeskFixture):
    def setUp(self):
        super().setUp()
        self.new_start = f"{self.day}T11:15:00+00:00"

    def test_change_booking_made_elsewhere(self):
        booking = self.system.add_booking(self.slot, "C2")
        reference = booking["reference"]
        self.assertEqual(self.desk.my_bookings(self.c2)["bookings"], [
            {**booking, "booking_id": reference},
        ])
        quote = self.desk.quote(self.c2, "change", reference=reference, start=self.new_start)

        changed = self.confirm(self.c2, quote, request_key="change")

        self.assertEqual(changed["status"], "changed")
        self.assertEqual(self.system.get(reference)["start"], self.new_start)
        self.assertIn(self.slot, self.system.open_times("S1", "P1", [self.day]))
        self.assertEqual(self.replay_for_new_quote(self.c2, "change"), {
            **changed, "message": changed["message"] + " This request was already used for your earlier booking."
            " The new quote was not booked.",
        })

    def test_cancel_booking_made_elsewhere_frees_slot(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        quote = self.desk.quote(self.c2, "cancel", reference=reference)
        self.assertIn("24 hours", quote["ask"])

        cancelled = self.confirm(self.c2, quote, request_key="cancel")

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(self.confirm(self.c2, quote), cancelled)
        self.assertIsNone(self.system.get(reference))
        self.assertIn(self.slot, self.system.open_times("S1", "P1", [self.day]))
        self.assertEqual(self.replay_for_new_quote(self.c2, "cancel"), {
            **cancelled, "message": cancelled["message"] + " This request was already used for your earlier booking."
            " The new quote was not booked.",
        })

    def test_cancel_quote_ignores_stale_staff_selector(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        quote = self.desk.quote(self.c2, "cancel", reference=reference, staff="stale-staff")

        self.assertIn("approval_id", quote, quote)
        self.assertEqual(self.confirm(self.c2, quote)["status"], "cancelled")
        self.assertIsNone(self.system.get(reference))

    def test_other_customer_cannot_see_or_change(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        refused = {"status": "refused", "reason": "not_yours"}

        self.assertEqual(self.desk.my_bookings(self.c3), {"bookings": []})
        status = self.desk.status(self.c3, reference)
        self.assertEqual({key: status[key] for key in refused}, refused)
        self.assertIsNone(status["reference"])
        self.assertIsNone(status.get("booking_id"))
        for kind in ("change", "cancel"):
            response = self.desk.quote(self.c3, kind, reference=reference, start=self.new_start)
            self.assertEqual(response, refused)

    def test_notice_boundary_inclusive(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        self.now = datetime.fromisoformat("2030-03-11T10:15:00+00:00").timestamp()
        for kind in ("change", "cancel"):
            with self.subTest(kind=kind):
                quote = self.desk.quote(self.c2, kind, reference=reference, start=self.new_start)
                self.assertIn("approval_id", quote)
                self.assertIn("24 hours", quote["ask"])
        self.service["staff"].append("P2")
        boundary_ref = self.system.add_booking({**self.slot, "staff": "P2"}, "C2")["reference"]
        boundary_quote = self.desk.quote(self.c2, "cancel", reference=boundary_ref)
        self.assertEqual(self.confirm(self.c2, boundary_quote)["status"], "cancelled")
        self.now += 60
        for kind in ("change", "cancel"):
            with self.subTest(kind=kind):
                refused = self.desk.quote(self.c2, kind, reference=reference, start=self.new_start)
                self.assertEqual(refused, {"status": "refused", "reason": "notice"})
        self.assertEqual(self.confirm(self.c2, quote)["reason"], "notice")
        self.assertIsNotNone(self.system.get(reference))

    def test_cancel_by_status_detected(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        self.system.faults.add("cancel_by_status")
        quote = self.desk.quote(self.c2, "cancel", reference=reference)

        result = self.confirm(self.c2, quote, request_key="unverified-cancel")
        self.assertEqual(result["status"], "cancel_unverified")
        self.assertNotIn(self.slot, self.system.open_times("S1", "P1", [self.day]))
        with self.journal.transaction() as db:
            self.assertEqual(db.execute("SELECT kind FROM events ORDER BY id DESC").fetchone()[0], "cancel_unverified")
        self.assert_nonbooking_replay(self.c2, "unverified-cancel", "cancel_unverified")

    def test_change_overlapping_own_slot(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        start = f"{self.day}T10:30:00+00:00"
        quote = self.desk.quote(self.c2, "change", reference=reference, start=start)

        self.assertEqual(self.confirm(self.c2, quote)["status"], "changed")
        self.assertEqual(self.system.get(reference)["start"], start)

    def test_change_out_of_band_requires_a_fresh_yes_to_cancel(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        quote = self.desk.quote(self.c2, "cancel", reference=reference)
        self.system.move(reference, {**self.slot, "start": self.new_start})

        result = self.confirm(self.c2, quote)

        self.assertEqual(result["status"], "terms_changed")
        self.assertEqual(result["quote"]["terms"]["start"], self.new_start)
        self.assertEqual(self.system.get(reference)["start"], self.new_start)
        self.assertEqual(self.confirm(self.c2, result["quote"])["status"], "cancelled")

    def test_lost_move_reply_is_read_back_without_moving_again(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        quote = self.desk.quote(self.c2, "change", reference=reference, start=self.new_start)
        self.system.fail_next("move", "unavailable", after_write=True)

        with patch.object(self.system, "move", wraps=self.system.move) as move:
            self.assertEqual(self.confirm(self.c2, quote)["status"], "pending")
            self.assertEqual(self.confirm(self.c2, quote)["status"], "changed")
            self.assertEqual(move.call_count, 1)

    def test_lost_cancel_reply_is_read_back_without_cancelling_again(self):
        reference = self.system.add_booking(self.slot, "C2")["reference"]
        quote = self.desk.quote(self.c2, "cancel", reference=reference)
        self.system.fail_next("cancel", "unavailable", after_write=True)

        with patch.object(self.system, "cancel", wraps=self.system.cancel) as cancel:
            self.assertEqual(self.confirm(self.c2, quote)["status"], "pending")
            self.assertEqual(self.confirm(self.c2, quote)["status"], "cancelled")
            self.assertEqual(cancel.call_count, 1)

    def test_busy_recheck_move_and_cancel_preserve_approval_and_adapter_hint(self):
        self.service["staff"].append("P2")
        for kind, method, staff, expected in (
            ("change", "open_times", "P1", "changed"), ("change", "move", "P2", "changed"),
            ("cancel", "cancel", "P1", "cancelled"),
        ):
            with self.subTest(kind=kind, method=method):
                source = self.system.add_booking({**self.slot, "staff": staff}, "C2")
                quote = self.desk.quote(self.c2, kind, reference=source["reference"], start=self.new_start)
                with patch.object(self.system, method, side_effect=AdapterError("busy", retry_after=9)):
                    result = self.confirm(self.c2, quote)
                    self.assertEqual((result["status"], result["reason"], result["retry_after"]), ("refused", "busy", 9))
                self.assertEqual(self.system.get(source["reference"]), source)
                self.assertEqual(self.confirm(self.c2, quote)["status"], expected)


class DeskPartyTests(DeskFixture):
    def setUp(self):
        super().setUp()
        self.service["staff"] = ["P1", "P2"]

    def test_party_checkpoint_keeps_the_write_start_time(self):
        self.service["staff"] = ["P1", "P2"]
        self.desk.settings = replace(self.settings, quote_expiry_minutes=30)
        quote = self.quote(self.c1, party=2)
        self.now += 20 * 60
        self.system.fail_next("book", "unavailable", skip=1)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.now += 20
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")

    def test_party_two_all_or_none(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "conflict", skip=1)

        result = self.confirm(self.c1, quote, request_key="partial-party")

        self.assertEqual(result["status"], "party_unavailable")
        self.assertEqual(self.system.customer_bookings("C1"), [])
        self.assertEqual(self.confirm(self.c1, quote), result)
        self.assertEqual(len(self.system.open_times("S1", None, [self.day])), 26)
        self.assert_nonbooking_replay(self.c1, "partial-party", "party_unavailable")

    def test_busy_before_first_party_member_reopens_the_approval(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "busy")
        result = self.confirm(self.c1, quote)
        self.assertEqual((result["status"], result["reason"], result["retry_after"]), ("refused", "busy", 1))
        self.assertEqual(self.system.customer_bookings("C1"), [])
        self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")
        self.assertEqual(len(self.system.customer_bookings("C1")), 2)

    def test_busy_after_first_party_member_rolls_back_without_reopening(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "busy", skip=1)
        result = self.confirm(self.c1, quote)
        self.assertEqual(result["status"], "party_unavailable")
        self.assertEqual(self.system.customer_bookings("C1"), [])
        self.assertEqual(self.confirm(self.c1, quote), result)

    def test_two_party_slots_have_separate_markers_and_all_references_in_the_journal(self):
        quote = self.quote(self.c1, party=2)

        result = self.confirm(self.c1, quote)

        self.assertEqual(result["status"], "booked")
        self.assertEqual(quote["terms"]["total_cents"], 16000)
        self.assertEqual(quote["terms"]["staff"], ["P1", "P2"])
        markers = [f'act:{quote["approval_id"]}:{index}' for index in (1, 2)]
        bookings = [self.system.find_by_marker(marker) for marker in markers]
        self.assertEqual([item["staff"] for item in bookings], ["P1", "P2"])
        with self.journal.transaction() as db:
            saved = json.loads(db.execute("SELECT result_json FROM writes").fetchone()[0])
        self.assertEqual(saved["references"], [item["reference"] for item in bookings])

    def test_party_lost_last_reply_reconciles_every_marker(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "unavailable", after_write=True, skip=1)

        with patch.object(self.system, "book", wraps=self.system.book) as book:
            self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
            self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")
            self.assertEqual(book.call_count, 2)
        self.assertEqual(len(self.system.customer_bookings("C1")), 2)

    def test_party_lost_marker_with_matching_native_booking_stays_pending(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "unavailable", after_write=True, skip=1)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        saved = self.system.customer_bookings("C1")
        reference = saved[1]["reference"]
        del self.system._markers[reference]

        self.now += 601
        result = self.confirm(self.c1, quote)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["reference"], reference)
        self.assertIsNone(result["booking_id"])
        self.assertEqual(result["message"], f"Staff should check whether booking ID {reference} matches.")
        self.assertEqual(self.system.customer_bookings("C1"), saved)

    def test_party_lost_first_reply_rolls_back_found_booking(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "unavailable", after_write=True)

        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "party_unavailable")
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_party_rollback_retries_after_an_unavailable_cancel(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "conflict", skip=1)
        self.system.fail_next("cancel", "unavailable")

        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.assertEqual(self.confirm(self.c1, quote)["status"], "party_unavailable")
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_party_releases_known_partial_booking_while_last_reply_is_unknown(self):
        quote = self.quote(self.c1, party=2)
        self.system.fail_next("book", "unavailable", skip=1)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")

        self.assertEqual(self.confirm(self.c1, quote)["status"], "pending")
        self.assertEqual(self.system.customer_bookings("C1"), [])

        # A delayed native save may appear after the first lookup.
        marker = f'act:{quote["approval_id"]}:2'
        self.system.add_booking({**self.slot, "staff": "P2"}, "C1", marker)
        self.assertEqual(self.confirm(self.c1, quote)["status"], "party_unavailable")
        self.assertEqual(self.system.customer_bookings("C1"), [])

    def test_slot_taken_offers_first_open_different_time(self):
        quote = self.quote(self.c1, party=1)
        self.system.add_booking(self.slot, "C2")

        refused = self.confirm(self.c1, quote)

        self.assertEqual(refused["reason"], "slot_taken")
        self.assertNotEqual(refused["quote"]["terms"]["start"], self.start)
