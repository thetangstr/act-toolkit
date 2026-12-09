import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from time import time

from actdesk.adapter import AdapterError
from actdesk.adaptertest import main
from actdesk.testing.fake import FakeSystem


class ConfiguredFake(FakeSystem):
    """Give the core fake the same settings-dict constructor as a real adapter."""

    instance = None

    def __init__(self, settings):
        service = {
            "id": "session", "name": "Session", "minutes": settings.get("minutes", 30),
            "price_cents": 4000, "currency": "USD", "staff": ["provider"],
        }
        hours = settings.get("hours", ("09:00", "17:00"))
        super().__init__([service], {"provider": hours}, settings.get("business_zone", "UTC"), time)
        if settings.get("cancel_by_status"):
            self.faults.add("cancel_by_status")
        if settings.get("no_conflict_guard"):
            self.faults.add("no_conflict_guard")
        self.customer = self.create_customer({"email": "test@example.test"})
        slot = self.open_times("session", "provider", [date(2099, 1, 1).isoformat()])[0]
        self.seed = self.add_booking(slot, self.customer["id"])
        ConfiguredFake.instance = self


class UnavailableFake(ConfiguredFake):
    def services(self):
        raise AdapterError("unavailable")


class UnimplementedSetup(ConfiguredFake):
    def find_customer(self, contact):
        raise NotImplementedError("private upstream details")


class UnimplementedRead(ConfiguredFake):
    def customer_bookings(self, customer_id):
        raise NotImplementedError("private upstream details")


class WrongCustomerRows(ConfiguredFake):
    def customer_bookings(self, customer_id):
        rows = super().customer_bookings(customer_id)
        if any(row != self.seed for row in rows):
            rows.append({**self.seed, "customer": "different-customer"})
        return rows


class WrongBooking(ConfiguredFake):
    def __init__(self, settings):
        self.bad_field = settings["bad_field"]
        super().__init__(settings)

    def book(self, slot, customer_id, marker):
        booking = super().book(slot, customer_id, marker)
        if self.bad_field == "customer":
            return {**booking, "customer": "different-customer"}
        fields = ("start", "end") if self.bad_field == "start" else ("end",)
        for field in fields:
            booking[field] = (datetime.fromisoformat(booking[field]) + timedelta(minutes=1)).isoformat()
        return booking


class PrefixMarker(ConfiguredFake):
    def find_by_marker(self, marker):
        exact = super().find_by_marker(marker)
        if exact is not None:
            return exact
        for candidate in self._markers.values():
            if marker.startswith(candidate) or candidate.startswith(marker):
                return super().find_by_marker(candidate)
        return None


class RejectsOverlappingMove(ConfiguredFake):
    def move(self, reference, slot):
        current = self.get(reference)
        if current and current["start"] < slot["start"] < current["end"]:
            raise AdapterError("conflict")
        return super().move(reference, slot)


class MoveWithoutAvailabilityCheck(ConfiguredFake):
    def _require_open(self, slot, ignoring=None):
        if ignoring is None:
            super()._require_open(slot)


class IgnoresEveryBooking(ConfiguredFake):
    def open_times(self, service, staff, days, ignoring=None):
        if ignoring is None:
            return super().open_times(service, staff, days)
        visible_bookings = self._bookings
        try:
            self._bookings = {}
            return super().open_times(service, staff, days, ignoring)
        finally:
            self._bookings = visible_bookings


class SlotFault(ConfiguredFake):
    def __init__(self, settings):
        self.fault = settings["fault"]
        self.old = None
        super().__init__(settings)

    def open_times(self, service, staff, days, ignoring=None):
        if self.fault == "ignoring fails":
            ignoring = None
        if self.fault == "booked slot visible" and hasattr(self, "seed"):
            rows = self.customer_bookings(self.customer["id"])
            if len(rows) == 2:
                ignoring = rows[1]["reference"]
        return [slot for slot in super().open_times(service, staff, days, ignoring)
                if self.old is None or slot["start"] != self.old["start"]]

    def move(self, reference, slot):
        old = self.get(reference)
        moved = super().move(reference, slot)
        if self.fault == "old slot stays blocked":
            self.old = old
        return moved


class MissingMarker(ConfiguredFake):
    def find_by_marker(self, marker):
        return None


class AdapterTestFakeTests(unittest.TestCase):
    def test_adaptertest_resolves_a_module_beside_the_settings_file(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            settings = folder / "adapter.json"
            settings.write_text("{}", encoding="utf-8")
            (folder / "local_contract_adapter.py").write_text(
                "from actdesk.tests.test_adaptertest_fake import ConfiguredFake\n", encoding="utf-8",
            )
            run = subprocess.run([
                sys.executable, "-B", "-m", "actdesk.adaptertest", "--adapter",
                "local_contract_adapter:ConfiguredFake", "--settings", str(settings),
                "--customer-email", "test@example.test",
            ], capture_output=True, text=True, timeout=5)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(sum(line.startswith("PASS ") for line in run.stdout.splitlines()), 11, run.stdout)

    def test_template_documents_the_contract_fields(self):
        from actdesk.adapters.template import TemplateAdapter

        for method, fields in (
            ("services", ("id", "name", "minutes", "price_cents", "currency", "staff", "staff_names")),
            ("open_times", ("service", "staff", "start")),
            ("find_customer", ("alias", "id", "name", "email", "phone")),
            ("create_customer", ("id", "name", "email", "phone")),
            ("customer_bookings", ("reference", "service", "staff", "start", "end", "customer", "live")),
        ):
            with self.subTest(method=method):
                doc = getattr(TemplateAdapter, method).__doc__
                for field in fields:
                    self.assertIn(f"`{field}`", doc)

    def run_check(self, adapter_class=ConfiguredFake, *, args=(), **settings):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "adapter.json"
            path.write_text(json.dumps(settings), encoding="utf-8")
            output = io.StringIO()
            errors = io.StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                code = main([
                    "--adapter", f"{__name__}:{adapter_class.__name__}", "--settings", str(path),
                    "--customer-email", "test@example.test", *args,
                ])
        fake = ConfiguredFake.instance
        self.assertEqual(FakeSystem.customer_bookings(fake, fake.customer["id"]), [fake.seed])
        return code, output.getvalue().splitlines(), errors.getvalue()

    def test_adaptertest_passes_fake(self):
        code, lines, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 11)
        self.assertTrue(all(line.startswith("PASS ") for line in lines))

    def test_adaptertest_fails_cancel_by_status_fake(self):
        code, lines, _ = self.run_check(cancel_by_status=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 11)
        self.assertTrue(any(line.startswith("FAIL ") and "cancel" in line.lower() for line in lines))

    def test_adaptertest_reports_failed_setup_without_traceback(self):
        code, lines, errors = self.run_check(UnavailableFake)
        self.assertEqual(code, 1)
        self.assertIn("AdapterError (unavailable)", errors)
        self.assertEqual(len(lines), 11)
        self.assertTrue(all(line.startswith("FAIL ") for line in lines))

    def test_adaptertest_reports_unimplemented_setup_on_every_rule(self):
        code, lines, errors = self.run_check(UnimplementedSetup)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 11)
        self.assertTrue(all(line.startswith("FAIL ") and "not implemented" in line for line in lines))
        self.assertIn("NotImplementedError", errors)
        self.assertNotIn("private upstream details", errors)

    def test_adaptertest_reports_an_unimplemented_rule(self):
        code, lines, _ = self.run_check(UnimplementedRead)
        self.assertEqual(code, 1)
        self.assertTrue(any(line.startswith("FAIL ") and "not implemented" in line for line in lines))
        self.assertTrue(any(line.startswith("PASS ") for line in lines))

    def test_adaptertest_rejects_any_other_customers_row(self):
        code, lines, _ = self.run_check(WrongCustomerRows)
        self.assertEqual(code, 1)
        self.assertTrue(any(line.startswith("FAIL ") and "customer_bookings" in line for line in lines))

    def test_adaptertest_checks_booking_customer_start_and_duration(self):
        for field in ("customer", "start", "end"):
            with self.subTest(field=field):
                code, lines, _ = self.run_check(WrongBooking, bad_field=field)
                self.assertEqual(code, 1)
                self.assertTrue(any(line.startswith("FAIL ") and "duration" in line for line in lines))

    def test_adaptertest_rejects_a_near_miss_marker(self):
        code, lines, _ = self.run_check(PrefixMarker)
        self.assertEqual(code, 1)
        self.assertTrue(any(line.startswith("FAIL ") and "near-miss" in line for line in lines))

    def test_adaptertest_requires_an_overlapping_move(self):
        code, lines, _ = self.run_check(RejectsOverlappingMove)
        self.assertEqual(code, 1)
        self.assertTrue(any(line.startswith("FAIL ") and "overlap" in line for line in lines))
        self.assertIn("PASS move frees the old slot", lines)

    def test_adaptertest_skips_overlap_on_a_grid_without_overlapping_starts(self):
        code, lines, _ = self.run_check(minutes=15)
        self.assertIn("SKIP move can overlap its own old time (not applicable)", lines)
        self.assertFalse(any(line.startswith("FAIL ") for line in lines), lines)
        self.assertEqual(code, 0)

    def test_adaptertest_catches_double_booking_faults(self):
        for adapter_class in (MoveWithoutAvailabilityCheck, IgnoresEveryBooking):
            with self.subTest(adapter=adapter_class.__name__):
                code, lines, _ = self.run_check(adapter_class)
                self.assertEqual([line for line in lines if line.startswith("FAIL ")],
                                 ["FAIL a conflicting move raises conflict and its target stays unavailable"])
                self.assertEqual(code, 1)

    def test_adaptertest_catches_slot_faults(self):
        for fault, rule in (
            ("booked slot visible", "booking removes the slot from open_times"),
            ("ignoring fails", "ignoring returns the booked slot"),
            ("old slot stays blocked", "move frees the old slot"),
        ):
            with self.subTest(fault=fault):
                code, lines, _ = self.run_check(SlotFault, fault=fault)
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL {rule}", lines)

    def test_adaptertest_catches_missing_marker(self):
        code, lines, _ = self.run_check(MissingMarker)
        self.assertEqual(code, 1)
        self.assertIn("FAIL find_by_marker finds the booking", lines)

    def test_adaptertest_catches_a_book_without_conflict_guard(self):
        code, lines, _ = self.run_check(no_conflict_guard=True)
        self.assertEqual(code, 1)
        self.assertIn("FAIL a conflicting book raises conflict", lines)

    def test_adaptertest_uses_explicit_zone_for_slot_days(self):
        code, _, _ = self.run_check(
            args=("--zone", "Pacific/Honolulu"), zone="UTC",
            business_zone="Pacific/Honolulu", hours=("20:00", "22:00"),
        )
        self.assertEqual(code, 0)
