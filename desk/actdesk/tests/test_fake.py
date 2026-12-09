import unittest
from datetime import datetime

from actdesk.adapter import AdapterError
from actdesk.testing.fake import FakeSystem


class FakeSystemTests(unittest.TestCase):
    def setUp(self):
        self.day = "2030-03-12"
        self.slot = {"service": "S1", "staff": "P1", "start": f"{self.day}T10:15:00+00:00"}
        self.system = FakeSystem(
            [{
                "id": "S1", "name": "Consultation", "minutes": 50,
                "price_cents": 8000, "currency": "USD", "staff": ["P1"],
            }],
            {"P1": ("09:00", "12:35")},
            "Europe/Lisbon",
            clock=lambda: datetime.fromisoformat("2030-03-11T12:00:00+00:00").timestamp(),
        )

    def open_times(self, ignoring=None):
        return self.system.open_times("S1", "P1", [self.day], ignoring=ignoring)

    def test_open_times_excludes_booked(self):
        self.system.add_booking(self.slot, "C1")

        starts = [slot["start"] for slot in self.open_times()]
        self.assertEqual(starts, [
            f"{self.day}T09:00:00+00:00",
            f"{self.day}T09:15:00+00:00",
            f"{self.day}T11:15:00+00:00",
            f"{self.day}T11:30:00+00:00",
            f"{self.day}T11:45:00+00:00",
        ])

    def test_ignoring_frees_own_slot(self):
        booking = self.system.add_booking(self.slot, "C1")

        self.assertIn(self.slot, self.open_times(ignoring=booking["reference"]))

    def test_book_conflict(self):
        self.system.add_booking(self.slot, "C1")

        with self.assertRaises(AdapterError) as caught:
            self.system.book(self.slot, "C2", "other")
        self.assertEqual(caught.exception.code, "conflict")
        self.assertEqual(self.system.customer_bookings("C2"), [])

    def test_lost_reply_injection(self):
        self.system.fail_next("book", "unavailable", after_write=True)

        with self.assertRaises(AdapterError) as caught:
            self.system.book(self.slot, "C1", "first")
        self.assertEqual(caught.exception.code, "unavailable")
        booking = self.system.find_by_marker("first")
        self.assertIsNotNone(booking)
        self.assertEqual(booking["customer"], "C1")
        self.assertEqual(booking["start"], self.slot["start"])
        self.assertEqual(self.system.customer_bookings("C1"), [booking])

    def test_cancel_by_status_fault_still_blocks(self):
        self.system.faults.add("cancel_by_status")
        booking = self.system.add_booking(self.slot, "C1")

        self.system.cancel(booking["reference"])

        self.assertFalse(self.system.get(booking["reference"])["live"])
        self.assertEqual(self.system.customer_bookings("C1"), [])
        self.assertNotIn(self.slot, self.open_times())

    def test_no_conflict_guard(self):
        self.system.add_booking(self.slot, "C1")
        self.system.faults.add("no_conflict_guard")

        booking = self.system.book(self.slot, "C2", "second")

        self.assertEqual(self.system.customer_bookings("C2"), [booking])
        self.assertEqual(booking["start"], self.slot["start"])

    def test_fail_next_can_skip_a_write(self):
        self.system.fail_next("book", "conflict", skip=1)
        self.system.book(self.slot, "C1", "first")
        other = {**self.slot, "start": f"{self.day}T11:15:00+00:00"}
        with self.assertRaisesRegex(AdapterError, "^conflict$"):
            self.system.book(other, "C2", "second")
        self.assertEqual(self.system.customer_bookings("C2"), [])
        self.system.book(other, "C2", "third")

    def test_fail_next_rejects_after_write_for_reads(self):
        for method in ("services", "open_times", "get", "find_by_marker", "find_customer", "customer_bookings"):
            with self.subTest(method=method), self.assertRaises(ValueError):
                self.system.fail_next(method, "unavailable", after_write=True)
