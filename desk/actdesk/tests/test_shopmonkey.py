import io
import json
import os
import secrets
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from queue import Queue
from threading import Thread
from unittest.mock import patch
from zoneinfo import ZoneInfo

from actdesk import adaptertest, check
from actdesk.adapter import AdapterError
from actdesk.server import serve
from actdesk.settings import Settings
from actdesk.testing.shopmonkey_fake import PAGE, FakeShopmonkey, _stamp, seeded

ZONE = "America/Chicago"
TOKEN_ENV = "ACTDESK_TEST_SHOPMONKEY_TOKEN"
WEEK = {day: ["08:00", "17:00"] for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}


def next_weekday(weekday: int) -> date:
    day = datetime.now(ZoneInfo(ZONE)).date() + timedelta(days=2)
    return day + timedelta(days=(weekday - day.weekday()) % 7)


class ShopmonkeyFixture(unittest.TestCase):
    def setUp(self):
        self.token = secrets.token_urlsafe(16)
        self.fake = seeded(self.token)
        self.url = self.enterContext(self.fake.serve())
        self.enterContext(patch.dict(os.environ, {TOKEN_ENV: self.token}))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        rotation, balance = [row["id"] for row in self.fake.canned.values() if row["bookable"]]
        self.rotation, self.balance = rotation, balance
        self.options = {
            "token_env": TOKEN_ENV, "base_url": self.url, "zone": ZONE, "bays": 1, "hours": WEEK,
            "slot_minutes": 30, "service_minutes": {rotation: 60, balance: 90},
            "lock_file": str(self.folder / "write.lock"),
        }
        self.customer = next(iter(self.fake.customers))

    def adapter(self, **overrides):
        from actdesk.adapters.shopmonkey import Shopmonkey

        return Shopmonkey({**self.options, **overrides})

    def at(self, day: date, clock: str) -> str:
        return datetime.combine(day, datetime.strptime(clock, "%H:%M").time(), ZoneInfo(ZONE)).isoformat()

    def writes(self):
        return [(method, path, body) for method, path, body in self.fake.requests if method != "GET"
                and not path.endswith("/search")]


class ShopmonkeyAdapterTests(ShopmonkeyFixture):
    def test_services_are_bookable_canned_services_with_configured_minutes(self):
        services = self.adapter().services()
        self.assertEqual(
            [(row["id"], row["name"], row["minutes"], row["price_cents"], row["currency"]) for row in services],
            [(self.rotation, "Tire rotation", 60, 4999, "USD"), (self.balance, "Mount and balance", 90, 12000, "USD")],
        )
        self.assertEqual(services[0]["staff"], ["bay-1"])
        self.assertEqual(services[0]["staff_names"], {"bay-1": "Bay 1"})

    def test_open_times_come_from_hours_bays_and_existing_appointments(self):
        day = next_weekday(0)
        adapter = self.adapter(bays=2, hours={"mon": ["08:00", "10:00"]})
        starts = lambda bay: [slot["start"] for slot in adapter.open_times(self.rotation, bay, [day.isoformat()])]
        self.assertEqual(starts("bay-1"), [self.at(day, "08:00"), self.at(day, "08:30"), self.at(day, "09:00")])
        self.assertEqual(adapter.open_times(self.rotation, None, [(day + timedelta(days=1)).isoformat()]), [])
        # An appointment made in Shopmonkey's own calendar has no bay, so it takes one bay's capacity.
        self.fake.add_appointment(startDate=self.at(day, "08:00"), endDate=self.at(day, "09:00"))
        self.assertEqual(starts("bay-2"), [self.at(day, "08:00"), self.at(day, "08:30"), self.at(day, "09:00")])
        self.fake.add_appointment(startDate=self.at(day, "08:30"), endDate=self.at(day, "09:00"))
        self.assertEqual(starts("bay-1"), [self.at(day, "09:00")])
        # Cancelled appointments and other locations do not block.
        self.fake.add_appointment(startDate=self.at(day, "09:00"), endDate=self.at(day, "10:00"),
                                  cancellationNote="Customer called")
        self.fake.add_appointment(startDate=self.at(day, "09:00"), endDate=self.at(day, "10:00"), locationId="loc_2")
        self.assertEqual(starts("bay-1"), [self.at(day, "09:00")])

    def test_book_writes_marker_bay_service_and_single_vehicle(self):
        day = next_weekday(1)
        adapter = self.adapter(bays=2)
        slot = {"service": self.rotation, "staff": "bay-2", "start": self.at(day, "10:00")}
        booking = adapter.book(slot, self.customer, "act:abc:1")
        self.assertEqual({key: booking[key] for key in ("service", "staff", "customer", "live")},
                         {"service": self.rotation, "staff": "bay-2", "customer": self.customer, "live": True})
        self.assertEqual(datetime.fromisoformat(booking["end"]) - datetime.fromisoformat(booking["start"]),
                         timedelta(minutes=60))
        row = self.fake.appointments[booking["reference"]]
        self.assertEqual((row["name"], row["color"], row["customerId"]), ("Tire rotation", "blue", self.customer))
        self.assertEqual(row["note"].splitlines()[0], "act:abc:1")
        self.assertEqual(row["vehicleId"], next(iter(self.fake.vehicles)))
        self.assertEqual(adapter.find_by_marker("act:abc:1"), booking)
        self.assertIsNone(adapter.find_by_marker("act:abc:"))
        self.assertEqual(adapter.customer_bookings(self.customer), [booking])

    def test_raw_api_accepts_overlap_but_adapter_refuses_a_taken_slot(self):
        day = next_weekday(2)
        start, end = self.at(day, "10:00"), self.at(day, "11:00")
        self.fake.add_appointment(startDate=start, endDate=end)
        self.fake.add_appointment(startDate=start, endDate=end)
        self.assertEqual(len(self.fake.appointments), 2)
        with self.assertRaises(AdapterError) as caught:
            self.adapter().book({"service": self.rotation, "staff": "bay-1", "start": start}, self.customer, "m")
        self.assertEqual(caught.exception.code, "conflict")
        self.assertEqual(len(self.fake.appointments), 2)

    def test_cancel_keeps_the_record_with_a_cancellation_note(self):
        day = next_weekday(3)
        adapter = self.adapter()
        slot = {"service": self.rotation, "staff": "bay-1", "start": self.at(day, "10:00")}
        booking = adapter.book(slot, self.customer, "act:cancel:1")
        adapter.cancel(booking["reference"])
        row = self.fake.appointments[booking["reference"]]
        self.assertTrue(row["cancellationNote"])
        self.assertFalse(adapter.get(booking["reference"])["live"])
        self.assertEqual(adapter.customer_bookings(self.customer), [])
        self.assertIn(slot, adapter.open_times(self.rotation, "bay-1", [day.isoformat()]))
        self.assertNotIn("DELETE", [method for method, _, _ in self.fake.requests])
        with self.assertRaises(AdapterError) as caught:
            adapter.move(booking["reference"], slot)
        self.assertEqual(caught.exception.code, "not_found")

    def test_move_updates_times_and_bay_and_keeps_the_marker(self):
        day = next_weekday(4)
        adapter = self.adapter(bays=2)
        booking = adapter.book({"service": self.rotation, "staff": "bay-1", "start": self.at(day, "10:00")},
                               self.customer, "act:move:1")
        target = {"service": self.rotation, "staff": "bay-2", "start": self.at(day, "10:30")}
        moved = adapter.move(booking["reference"], target)
        self.assertEqual((moved["reference"], moved["staff"], moved["start"]),
                         (booking["reference"], "bay-2", target["start"]))
        self.assertEqual(adapter.find_by_marker("act:move:1"), moved)
        self.assertEqual(self.writes()[-1][0:2], ("PUT", f"/v3/appointment/{booking['reference']}"))

    def test_lost_create_reply_is_unavailable_and_found_by_marker(self):
        day = next_weekday(5)
        self.fake.fail_next("POST", "/v3/appointment")
        adapter = self.adapter(timeout_seconds=2)
        with self.assertRaises(AdapterError) as caught:
            adapter.book({"service": self.rotation, "staff": "bay-1", "start": self.at(day, "10:00")},
                         self.customer, "act:lost:1")
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertEqual(adapter.find_by_marker("act:lost:1")["start"], self.at(day, "10:00"))

    def test_error_mapping(self):
        adapter = self.adapter()
        for status, code in ((400, "rejected"), (401, "rejected"), (403, "rejected"),
                             (404, "not_found"), (500, "unavailable"), (503, "unavailable")):
            with self.subTest(status=status):
                self.fake.fail_next("POST", "/v3/appointment/search", status)
                with self.assertRaises(AdapterError) as caught:
                    adapter.customer_bookings(self.customer)
                self.assertEqual(caught.exception.code, code)
        self.fake.fail_next("POST", "/v3/appointment/search", 429)
        with self.assertRaises(AdapterError) as caught:
            adapter.customer_bookings(self.customer)
        self.assertEqual((caught.exception.code, caught.exception.retry_after), ("busy", 7))
        self.assertIsNone(adapter.get("apt_missing"))

    def test_customers_by_email_or_phone_and_creation(self):
        adapter = self.adapter()
        by_email = adapter.find_customer({"email": " Jordan.Customer@Example.test ", "phone": ""})
        self.assertEqual(by_email["id"], self.customer)
        self.assertEqual(adapter.find_customer({"email": "", "phone": "+15550100001"})["id"], self.customer)
        self.assertIsNone(adapter.find_customer({"email": "nobody@example.test", "phone": ""}))
        created = adapter.create_customer({"name": "Sam Lee", "email": "sam@example.test", "phone": "+15550109999"})
        self.assertEqual((created["name"], created["email"], created["phone"]),
                         ("Sam Lee", "sam@example.test", "+15550109999"))
        row = self.fake.customers[created["id"]]
        self.assertEqual((row["customerType"], row["firstName"], row["lastName"]), ("Customer", "Sam", "Lee"))
        self.assertTrue(adapter.customer_matches(created["id"], {"email": "sam@example.test", "phone": ""}))
        self.assertFalse(adapter.customer_matches(created["id"], {"email": "other@example.test", "phone": ""}))
        with self.assertRaises(AdapterError) as caught:
            adapter.create_customer({"name": "No Contact", "email": "", "phone": ""})
        self.assertEqual(caught.exception.code, "email_required")

    def test_settings_refuse_plain_http_off_loopback_and_never_hold_the_token_in_repr(self):
        with self.assertRaises(ValueError):
            self.adapter(base_url="http://api.shopmonkey.cloud")
        with patch.dict(os.environ, {TOKEN_ENV: ""}):
            with self.assertRaises(ValueError) as caught:
                self.adapter()
        self.assertIn(TOKEN_ENV, str(caught.exception))
        self.assertNotIn(self.token, repr(self.adapter()))

    def test_confirm_scope_is_a_cross_process_write_lock(self):
        first, second = self.adapter(), self.adapter(lock_wait_seconds=0.2)
        with first.confirm_scope():
            with self.assertRaises(AdapterError) as caught:
                with second.confirm_scope():
                    pass
        self.assertEqual(caught.exception.code, "busy")
        with second.confirm_scope():
            pass

    def searches(self):
        return [body for method, path, body in self.fake.requests if path == "/v3/appointment/search"]

    def test_every_search_includes_unassigned_appointments(self):
        day = next_weekday(0)
        adapter = self.adapter()
        booking = adapter.book({"service": self.rotation, "staff": "bay-1", "start": self.at(day, "10:00")},
                               self.customer, "act:unassigned:1")
        # Desk bookings carry no technician, so a search without the flag would not see them.
        self.assertEqual(self.fake.appointments[booking["reference"]]["technicianIds"], [])
        self.assertNotIn({"service": self.rotation, "staff": "bay-1", "start": self.at(day, "10:00")},
                         adapter.open_times(self.rotation, "bay-1", [day.isoformat()]))
        self.assertEqual(adapter.find_by_marker("act:unassigned:1"), booking)
        self.assertEqual(adapter.customer_bookings(self.customer), [booking])
        self.assertTrue(self.searches())
        self.assertTrue(all(body["where"].get("includeUnassigned") is True for body in self.searches()))

    def test_book_searches_right_before_it_creates(self):
        day = next_weekday(1)
        self.adapter().book({"service": self.rotation, "staff": "bay-1", "start": self.at(day, "10:00")},
                            self.customer, "act:order:1")
        paths = [(method, path) for method, path, _ in self.fake.requests]
        create = paths.index(("POST", "/v3/appointment"))
        self.assertEqual(paths[create - 1], ("POST", "/v3/appointment/search"))
        self.assertIn(("GET", f"/v3/customer/{self.customer}/vehicle"), paths[:create - 1])

    def test_ambiguous_contact_is_refused(self):
        adapter = self.adapter()
        twin = self.fake._create_customer({
            "customerType": "Customer", "firstName": "Other", "lastName": "Person",
            "emails": [{"email": "JORDAN.customer@example.test", "primary": True}],
            "phoneNumbers": [{"number": "+15550100002", "primary": True}],
        })["data"]
        for contact in ({"email": "jordan.customer@example.test", "phone": ""}, {"email": "", "phone": "+15550100002"}):
            with self.subTest(contact=contact):
                with self.assertRaises(AdapterError) as caught:
                    adapter.find_customer(contact)
                self.assertEqual(caught.exception.code, "ambiguous_customer")
        # A deleted duplicate no longer makes the match ambiguous.
        self.fake.customers[twin["id"]]["deleted"] = True
        self.assertEqual(adapter.find_customer({"email": "jordan.customer@example.test", "phone": ""})["id"],
                         self.customer)

    def raw_appointment(self, **fields):
        row = self.fake.add_appointment(startDate=self.at(next_weekday(2), "08:00"),
                                        endDate=self.at(next_weekday(2), "09:00"))
        self.fake.appointments[row["id"]].update(fields)
        return row["id"]

    def test_a_date_without_an_offset_is_unavailable_not_a_crash(self):
        day = next_weekday(2)
        reference = self.raw_appointment(startDate=f"{day.isoformat()}T10:00:00", endDate=f"{day.isoformat()}T11:00:00",
                                         customerId=self.customer)
        adapter = self.adapter()
        for call in (lambda: adapter.open_times(self.rotation, None, [day.isoformat()]),
                     lambda: adapter.get(reference), lambda: adapter.customer_bookings(self.customer)):
            with self.assertRaises(AdapterError) as caught:
                call()
            self.assertEqual(caught.exception.code, "unavailable")
        self.fake.appointments[reference]["startDate"] = "not a date"
        with self.assertRaises(AdapterError) as caught:
            adapter.open_times(self.rotation, None, [day.isoformat()])
        self.assertEqual(caught.exception.code, "unavailable")

    def test_a_missing_end_blocks_one_slot_length(self):
        day = next_weekday(2)
        adapter = self.adapter(hours={day.strftime("%a").lower(): ["08:00", "12:00"]})
        reference = self.raw_appointment(startDate=_stamp(self.at(day, "10:00")), endDate=None, allDay=True)
        starts = [slot["start"] for slot in adapter.open_times(self.rotation, "bay-1", [day.isoformat()])]
        # A 60-minute service overlaps 10:00-10:30 only when it starts at 09:30 or 10:00.
        self.assertEqual(starts, [self.at(day, clock) for clock in ("08:00", "08:30", "09:00", "10:30", "11:00")])
        booking = adapter.get(reference)
        self.assertEqual(datetime.fromisoformat(booking["end"]) - datetime.fromisoformat(booking["start"]),
                         timedelta(minutes=30))

    def test_marker_recovery_has_a_request_budget(self):
        day = next_weekday(3)
        for _ in range(PAGE + 1):
            self.fake.add_appointment(startDate=self.at(day, "08:00"), endDate=self.at(day, "09:00"))
        adapter = self.adapter(marker_search_pages=1)
        before = len(self.searches())
        with self.assertRaises(AdapterError) as caught:
            adapter.find_by_marker("act:never:1")
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertEqual(len(self.searches()) - before, 1)
        self.assertIsNone(self.adapter(marker_search_pages=2).find_by_marker("act:never:1"))
        with self.assertRaises(ValueError):
            self.adapter(marker_search_pages=0)

    def test_get_lists_page_by_meta(self):
        for number in range(PAGE - len(self.fake.canned)):
            self.fake.add_canned_service(f"Extra {number}", 100, bookable=False)
        self.assertEqual(len(self.fake.canned), PAGE)
        self.adapter().services()
        self.assertEqual(sum(path == "/v3/canned_service" for _, path, _ in self.fake.requests), 1)
        extra = self.fake.add_canned_service("Late addition", 2500)
        services = self.adapter(service_minutes={**self.options["service_minutes"], extra["id"]: 30}).services()
        self.assertIn(extra["id"], [row["id"] for row in services])
        self.assertEqual(sum(path == "/v3/canned_service" for _, path, _ in self.fake.requests), 3)


class ShopmonkeyContractTests(ShopmonkeyFixture):
    def settings_file(self):
        path = self.folder / "adapter.json"
        path.write_text(json.dumps({**self.options, "check": {"notice_minutes": 1440}}), encoding="utf-8")
        return path

    def test_adaptertest_passes_against_the_fake(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = adaptertest.main([
                "--adapter", "actdesk.adapters.shopmonkey:Shopmonkey", "--settings", str(self.settings_file()),
                "--customer-email", "jordan.customer@example.test",
            ])
        lines = output.getvalue().splitlines()
        self.assertEqual(code, 0, output.getvalue() + errors.getvalue())
        self.assertEqual(sum(line.startswith("PASS ") for line in lines), 11, lines)

    def test_check_passes_against_a_desk_on_the_fake(self):
        from actdesk.adapters.shopmonkey import Shopmonkey

        tokens = self.folder / "customers.json"
        tokens.write_text(json.dumps({
            secrets.token_urlsafe(24): {"alias": f"c{n}", "name": f"Test Customer {n}", "email": email, "phone": ""}
            for n, email in ((1, "jordan.customer@example.test"), (2, "riley.customer@example.test"))
        }), encoding="utf-8")
        settings = Settings(
            business_name="Test Tires", zone=ZONE, services_wording={}, rules_text="Give us a day's notice.",
            payment_text="Pay at the shop.", notice_minutes=1440, identity={"kind": "bearer_file"}, smtp=None,
            approval_routes=["relayed_yes"], request_id_meta_key="assistant/request_id",
            state_dir=str(self.folder), listen={"host": "127.0.0.1"}, adapter={}, extensions=None,
            identity_path=str(tokens), listen_port=0,
        )
        ready = Queue()
        Thread(target=serve, args=(settings, Shopmonkey(self.options)), kwargs={"ready": ready.put},
               daemon=True).start()
        http = ready.get(timeout=5)
        self.addCleanup(http.shutdown)
        path = self.folder / "check-adapter.json"
        path.write_text(json.dumps({**self.options, "check": {
            "notice_minutes": 1440, "request_id_meta_key": "assistant/request_id"}}), encoding="utf-8")
        output = io.StringIO()
        with redirect_stdout(output):
            code = check.main([
                "--mcp", f"http://127.0.0.1:{http.server_port}/mcp", "--tokens", str(tokens),
                "--adapter", "actdesk.adapters.shopmonkey:Shopmonkey", "--adapter-settings", str(path),
            ])
        text = output.getvalue()
        self.assertEqual(code, 0, text)
        for journey in ("plain booking", "busy slot refused", "change frees the old time", "cancel frees the time",
                        "booking made outside the desk", "another customer refused", "late change", "approval misuse"):
            self.assertIn(f"PASS {journey}", text)


if __name__ == "__main__":
    unittest.main()
