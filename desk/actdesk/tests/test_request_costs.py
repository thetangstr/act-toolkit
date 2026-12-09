"""Check MCP behavior and request costs against an in-memory Easy!Appointments."""

import io
import json
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from actdesk.adapters.easy_appointments import EasyAppointments
from actdesk.check import MCP
from actdesk.server import serve
from actdesk.tests.test_desk_book import DeskFixture
from actdesk.tests.test_easy_appointments import SETTINGS, service


class _NativeFixture:
    def __init__(self):
        self.calls = []
        self.appointments = {}
        self.services = {1: service()}
        self.customers = {
            2: {"id": 2, "firstName": "Guest", "lastName": "", "email": "guest@example.test", "phone": ""},
        }
        self.settings = {"future_booking_limit": "90", "book_advance_timeout": "0"}
        hours = {"start": "09:00", "end": "17:00", "breaks": []}
        week = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        self.providers = [
            {"id": number, "services": [1], "timezone": "UTC",
             "firstName": name, "lastName": "Provider", "settings": {"workingPlan": dict.fromkeys(week, hours)}}
            for number, name in enumerate(("Avery", "Casey"), 1)
        ]

    def open(self, request, *, timeout):
        url = urlsplit(request.full_url)
        path = url.path.removeprefix("/index.php/api/v1/")
        method = request.method
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        body = json.loads(request.data) if request.data else None
        self.calls.append((method, path))
        try:
            payload = self.route(method, path, query, body)
        except KeyError:
            raise HTTPError(request.full_url, 404, "Missing fixture row", {}, None) from None
        reply = io.BytesIO(json.dumps(payload).encode())
        reply.status = 204 if method == "DELETE" else 200
        return reply

    def route(self, method, path, query, body):
        number = int(path.rsplit("/", 1)[-1]) if path.startswith("appointments/") else 1
        if (method == "POST" and path == "appointments") or (method == "PUT" and path.startswith("appointments/")):
            saved = {**self.appointments.get(number, {}), **body, "id": number}
            if method == "POST":
                end = datetime.fromisoformat(saved["start"]) + timedelta(minutes=30)
                saved["end"] = end.isoformat(sep=" ")
            self.appointments[number] = saved
            return saved
        if method == "DELETE" and path.startswith("appointments/"):
            return self.appointments.pop(number)
        if path.startswith("appointments/"):
            return self.appointments[number]
        if path == "appointments":
            return [
                item for item in self.appointments.values()
                if all(str(item[field]) == query[field] for field in ("providerId", "customerId") if field in query)
            ]
        if path == "availabilities":
            rows = [(datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]))
                    for row in self.appointments.values() if str(row["providerId"]) == query["providerId"]]
            starts = (datetime.fromisoformat(query["date"] + "T12:00") + timedelta(minutes=minute)
                      for minute in range(0, 121, 15))
            return [start.strftime("%H:%M") for start in starts
                    if not any(start < end and begin < start + timedelta(minutes=30) for begin, end in rows)]
        if path == "customers":
            return list(self.customers.values())
        if path == "services":
            return list(self.services.values())
        if path.startswith("services/"):
            return self.services[int(path.rsplit("/", 1)[-1])]
        if path.startswith("customers/"):
            return self.customers[int(path.rsplit("/", 1)[-1])]
        if path.startswith("settings/"):
            return {"value": self.settings[path.rsplit("/", 1)[-1]]}
        return {
            "providers": self.providers,
            "working_plan_exceptions": [],
            "unavailabilities": [],
            "blocked_periods": [],
        }[path]


class RequestCosts(DeskFixture):
    maxDiff = None

    def setUp(self):
        super().setUp()
        state = Path(self.settings.state_dir)
        identity = state / "identities.json"
        bearer = secrets.token_urlsafe(24)
        identity.write_text(json.dumps({bearer: {
            "alias": "guest", "name": "Guest", "email": "guest@example.test", "phone": "",
        }}), encoding="utf-8")
        settings = replace(self.settings, zone="UTC", identity_path=str(identity), listen_port=0)
        with patch.dict("os.environ", {
            SETTINGS["url_env"]: "http://127.0.0.1:18001", SETTINGS["token_env"]: secrets.token_urlsafe(24),
        }), patch("actdesk.adapters.easy_appointments.gettempdir", return_value=str(state)):
            adapter = EasyAppointments(SETTINGS)
        self.native = _NativeFixture()
        self.enterContext(patch.object(adapter._opener, "open", self.native.open))
        self.enterContext(patch.object(adapter._budget, "wait"))
        self.adapter = adapter
        self.day = datetime.now(UTC).date() + timedelta(days=4)
        ready = Queue()
        thread = Thread(target=serve, args=(settings, adapter), kwargs={"ready": ready.put}, daemon=True)
        thread.start()
        server = ready.get(timeout=5)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        self.client = MCP(urlsplit(f"http://127.0.0.1:{server.server_port}/mcp"), bearer, 5)

    def _tool(self, name, **arguments):
        return self.client.tool(name, arguments, {})

    def _quote_start(self, **arguments):
        return self._tool("quote", service="1", staff="1", start=f"{self.day}T12:00:00+00:00", **arguments)

    def _accept(self, quote):
        return self._tool("confirm", approval_id=quote["approval_id"], answer="yes")

    def _native_booking(self, start="12:00:00", end="12:30:00"):
        return {
            "id": 1, "customerId": 2, "providerId": 1, "serviceId": 1, "status": "Booked",
            "start": f"{self.day} {start}", "end": f"{self.day} {end}",
        }

    def test_price_edits_invalidate_approval_with_a_warm_catalog(self):
        with patch("actdesk.adapters.easy_appointments.clock.monotonic", return_value=100):
            quote = self._quote_start()
            self.assertEqual(quote["terms"]["total_cents"], 4000)
            for price in (43, 46):
                self.native.services[1]["price"] = price
                result = self._accept(quote)
                self.assertEqual(result["status"], "terms_changed")
                quote = result["quote"]
                self.assertEqual(quote["terms"]["total_cents"], price * 100)
            self.assertEqual(self.native.appointments, {})

    def test_confirm_rejects_service_made_private_with_a_warm_catalog(self):
        quote = self._quote_start()
        self.native.services[1]["isPrivate"] = True
        result = self._accept(quote)
        self.assertEqual(result.get("reason"), "slot_taken")
        self.assertEqual(self.native.appointments, {})

    def test_confirm_open_times_uses_current_service_duration(self):
        day = str(self.day)
        slot = {"staff": "1", "service": "1", "start": f"{day}T12:00:00+00:00"}
        self.native.services[1]["attendantsNumber"] = 2
        self.native.appointments[1] = self._native_booking(start="12:30:00", end="13:00:00")
        with self.adapter.read_scope():
            self.assertIn(slot, self.adapter.open_times("1", "1", [day]))
        self.native.services[1]["duration"] = 50
        with self.adapter.confirm_scope():
            self.assertNotIn(slot, self.adapter.open_times("1", "1", [day]))

    def test_confirm_reads_appointment_moved_or_cancelled_between_calls(self):
        for moved in (True, False):
            with self.subTest(moved=moved):
                self.native.appointments[1] = self._native_booking()
                quote = self._tool("quote", kind="cancel", reference="1")
                self.assertIn("approval_id", quote)
                if moved:
                    self.native.appointments[1] = self._native_booking(start="13:00:00", end="13:30:00")
                    result = self._accept(quote)
                    self.assertEqual(result["status"], "terms_changed")
                    self.assertEqual(result["quote"]["terms"]["previous"]["start"],
                                     f"{self.day}T13:00:00+00:00")
                    self.assertIn(1, self.native.appointments)
                else:
                    del self.native.appointments[1]
                    self.assertEqual(self._accept(quote).get("reason"), "not_yours")
                self.assertNotIn(("DELETE", "appointments/1"), self.native.calls)

    def test_cancel_reads_native_state_after_delete(self):
        self.native.appointments[1] = self._native_booking()
        quote = self._tool("quote", kind="cancel", reference="1")
        cancelled = self._accept(quote)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["reference"], "1")
        self.assertEqual(cancelled.get("booking_id"), "1")
        self.assertIn("booking ID 1", cancelled["message"])
        self.assertEqual(self._accept(quote), cancelled)
        receipt = self._tool("status", reference="1")
        self.assertEqual((receipt["status"], receipt["reference"]), ("cancelled", "1"))
        self.assertEqual(receipt.get("booking_id"), "1")
        self.assertIn("booking ID 1", receipt["message"])
        self.assertEqual(self.native.appointments, {})

    def test_confirm_refreshes_provider_links(self):
        quote = self._quote_start()
        self.native.providers[0]["services"] = []
        result = self._accept(quote)
        self.assertEqual(result["status"], "terms_changed")
        self.assertEqual(self.native.appointments, {})

    def test_confirm_move_refreshes_scheduling_policy(self):
        self.native.appointments[1] = self._native_booking()
        quote = self._tool("quote", kind="change", reference="1", start=f"{self.day}T12:15:00+00:00")
        self.assertIn("approval_id", quote)
        self.native.settings["future_booking_limit"] = "0"
        result = self._accept(quote)
        self.assertEqual(result.get("reason"), "slot_taken")
        self.assertEqual(self.native.appointments[1], self._native_booking())

    def test_confirm_refuses_deleted_native_customer_and_next_quote_resolves_replacement(self):
        quote = self._quote_start()
        removed = self.native.customers.pop(2)
        start = len(self.native.calls)
        self.assertEqual(self._accept(quote).get("reason"), "not_yours")
        self.assertEqual(self.native.calls[start:].count(("GET", "customers/2")), 1)
        self.assertEqual(self.native.appointments, {})
        with self.journal.transaction() as db:
            state, = db.execute("SELECT state FROM approvals WHERE id = ?", (quote["approval_id"],)).fetchone()
        self.assertEqual(state, "open")

        self.native.customers[3] = {**removed, "id": 3}
        replacement = self._quote_start()
        start = len(self.native.calls)
        self.assertEqual(self._accept(replacement)["status"], "booked")
        self.assertEqual(self.native.calls[start:].count(("GET", "customers/3")), 1)
        self.assertEqual(self.native.appointments[1]["customerId"], 3)

    def test_confirm_refuses_native_customer_whose_email_changed(self):
        quote = self._quote_start()
        self.native.customers[2]["email"] = "other@example.test"
        start = len(self.native.calls)
        self.assertEqual(self._accept(quote).get("reason"), "not_yours")
        self.assertEqual(self.native.calls[start:].count(("GET", "customers/2")), 1)
        self.assertEqual(self.native.appointments, {})

    def test_availability_cache_can_grow_during_a_lookup(self):
        cache = self.adapter._availability
        day, other_day = self.day, self.day + timedelta(days=1)
        first = self._tool("availability", service="1", day_from=str(day), day_to=str(day))
        self._tool("availability", service="1", day_from=str(other_day), day_to=str(other_day))
        last_key = next(reversed(cache))
        expires, slots = cache.pop(last_key)

        class DaysDuringInsert(frozenset):
            def __ge__(self, requested):
                # Model another tool filling a cache entry while this lookup is in progress.
                third_day = other_day + timedelta(days=1)
                cache[(*last_key[:-1], frozenset({third_day}))] = (expires, [])
                return super().__ge__(requested)

        cache[(*last_key[:-1], DaysDuringInsert({other_day}))] = (expires, slots)
        self.assertEqual(self._tool("availability", service="1", day_from=str(day), day_to=str(day)), first)

    def test_confirm_busy_before_lock_does_not_spend_the_approval(self):
        quote = self._quote_start()
        before = list(self.native.calls)
        with self.adapter.confirm_scope(), patch("actdesk.adapters.easy_appointments.clock") as clock:
            clock.monotonic.side_effect = (100, 110)
            refusal = self._accept(quote)
        self.assertEqual((refusal["reason"], refusal["retry_after"]), ("busy", 1))
        self.assertEqual(self.native.calls, before)
        with self.journal.transaction() as db:
            state, = db.execute("SELECT state FROM approvals WHERE id = ?", (quote["approval_id"],)).fetchone()
            self.assertEqual(state, "open")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM writes").fetchone()[0], 0)
        self.assertEqual(self._accept(quote)["status"], "booked")

    def test_requests_per_tool(self):
        counts = {}

        def tool(label, name, **arguments):
            before = len(self.native.calls)
            result = self.client.tool(name, arguments, {})
            counts[label] = len(self.native.calls) - before
            return result

        day = self.day
        tool("offerings cold", "offerings")
        week = tool("availability 7 days", "availability", service="1",
                    day_from=str(day), day_to=str(day + timedelta(days=6)))
        tool("availability 7 days repeated", "availability", service="1",
             day_from=str(day), day_to=str(day + timedelta(days=6)))
        tool("availability 31 days requested", "availability", service="1",
             day_from=str(day + timedelta(days=14)), day_to=str(day + timedelta(days=44)))
        tool("my_bookings cold identity", "my_bookings")
        tool("my_bookings warm identity", "my_bookings")
        start = next(slot["start"] for slot in week["slots"] if slot["staff"] == "1")
        quote = tool("quote book", "quote", service="1", start=start)
        booked = tool("confirm book", "confirm", approval_id=quote["approval_id"], answer="yes")
        self.assertEqual(booked["status"], "booked")
        reference = booked["reference"]
        # The comparison assumes the two scheduling settings are warm.
        self.adapter._setting("future_booking_limit", 90)
        self.adapter._setting("book_advance_timeout", 0)
        quote = tool("quote change same day", "quote", kind="change", reference=reference, start=f"{day}T12:15:00+00:00")
        changed = tool("confirm change same day", "confirm", approval_id=quote["approval_id"], answer="yes")
        self.assertEqual(changed["status"], "changed")
        target = day + timedelta(days=1)
        quote = tool("quote change other day", "quote", kind="change", reference=reference, start=f"{target}T12:00:00+00:00")
        changed = tool("confirm change other day", "confirm", approval_id=quote["approval_id"], answer="yes")
        self.assertEqual(changed["status"], "changed")
        tool("status", "status", reference=reference)
        quote = tool("quote cancel", "quote", kind="cancel", reference=reference)
        cancelled = tool("confirm cancel", "confirm", approval_id=quote["approval_id"], answer="yes")
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(counts, {
            "offerings cold": 2,
            "availability 7 days": 14,
            "availability 7 days repeated": 0,
            "availability 31 days requested": 14,
            "my_bookings cold identity": 2,
            "my_bookings warm identity": 1,
            "quote book": 0,
            "confirm book": 6,
            "quote change same day": 7,
            "confirm change same day": 13,
            "quote change other day": 3,
            "confirm change other day": 7,
            "status": 1,
            "quote cancel": 1,
            "confirm cancel": 7,
        })

    def test_quote_cache_expires_and_never_allows_a_conflicting_write(self):
        day = self.day.isoformat()
        start = f"{day}T12:00:00+00:00"
        arguments = {"service": "1", "staff": "1", "day_from": day, "day_to": day}

        def offered():
            slots = self.client.tool("availability", arguments, {})["slots"]
            return any(slot["start"] == start for slot in slots)

        with patch("actdesk.adapters.easy_appointments.clock.monotonic", return_value=100) as monotonic:
            self.assertTrue(offered())
            quote = self.client.tool("quote", {"service": "1", "staff": "1", "start": start}, {})
            self.native.appointments[10] = {
                "id": 10, "customerId": 99, "providerId": 1, "serviceId": 1, "status": "Booked",
                "start": f"{day} 12:00:00", "end": f"{day} 12:30:00",
            }
            monotonic.return_value = 159.9
            self.assertTrue(offered())
            refused = self.client.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"}, {})
            self.assertEqual(refused.get("reason"), "slot_taken")
            self.assertNotIn(("POST", "appointments"), self.native.calls)
            monotonic.return_value = 160
            self.assertFalse(offered())
