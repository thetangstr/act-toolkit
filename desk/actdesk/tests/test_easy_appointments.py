"""Offline HTTP contract checks for the Easy!Appointments adapter."""

import json
import os
import selectors
import subprocess
import sys
import tempfile
import unittest
from collections import deque
from contextlib import contextmanager, nullcontext
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from sys import get_int_max_str_digits
from threading import Event, Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from actdesk.adapter import AdapterError
from actdesk.adapters.easy_appointments import EasyAppointments


SETTINGS = {"url_env": "STUB_EA_URL", "token_env": "STUB_EA_TOKEN", "zone": "UTC"}


@contextmanager
def stub(respond, *, writes=None, budget_directory=None, **settings):
    calls = []
    release = Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def request_api(self):
            url = urlsplit(self.path)
            resource = url.path.removeprefix("/index.php/api/v1/")
            query = parse_qs(url.query)
            calls.append((self.command, resource, query))
            if writes is not None and self.command in {"POST", "PUT"}:
                writes.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, headers, payload = respond(resource, query)
            if status is None:
                return
            if status == "stall":
                release.wait(2)
                return
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(payload if isinstance(payload, bytes) else json.dumps(payload).encode())

        do_GET = do_POST = do_PUT = request_api

    budget = tempfile.TemporaryDirectory() if budget_directory is None else nullcontext(budget_directory)
    with budget as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            with patch.dict(os.environ, {
                "STUB_EA_URL": f"http://127.0.0.1:{server.server_port}", "STUB_EA_TOKEN": "stub",
            }), patch("actdesk.adapters.easy_appointments.gettempdir", return_value=directory):
                yield EasyAppointments({**SETTINGS, **settings}), calls
        finally:
            release.set()
            server.shutdown()
            worker.join()


def response(payload):
    return 200, {}, payload


def service(**fields):
    return {"id": 1, "name": "Session", "duration": 30, "price": 40, "currency": "USD",
            "attendantsNumber": 1, "isPrivate": False, **fields}


def routes_for_write(day):
    return {
        "services": response([service()]),
        "providers": response([{"id": 1, "services": [1], "timezone": "UTC"}]),
        "availabilities": response(["12:00"]),
        "appointments/1": response({
            "id": 1, "serviceId": 1, "providerId": 1, "customerId": 2, "status": "Booked",
            "start": f"{day - timedelta(days=1)} 12:00:00", "end": f"{day - timedelta(days=1)} 12:30:00",
        }),
        "appointments": response({
            "id": 2, "serviceId": 1, "providerId": 1, "customerId": 2, "status": "Booked",
            "start": f"{day} 12:00:00", "end": f"{day} 12:30:00",
        }),
    }


class EasyAppointmentsTests(unittest.TestCase):
    def test_error_mapping_from_stub_server(self):
        cases = [
            (400, "rejected"), (401, "rejected"), (403, "rejected"), (404, "not_found"),
            (408, "unavailable"), (409, "conflict"), (422, "rejected"), (429, "unavailable"),
            (500, "unavailable"), (None, "unavailable"), ("stall", "unavailable"),
        ]
        for status, code in cases:
            with self.subTest(status=status), stub(lambda *_: (status, {}, {}), timeout_seconds=0.05) as (adapter, _):
                with self.assertRaises(AdapterError) as error:
                    adapter.find_customer({"email": "guest@example.test"})
                self.assertEqual(error.exception.code, code)

    def test_create_customer_reports_uncertain_post_as_unavailable(self):
        for status in (None, "stall", 201):
            with self.subTest(status=status), stub(
                lambda *_: (status, {}, b"not JSON"), timeout_seconds=0.05,
            ) as (adapter, calls):
                with self.assertRaises(AdapterError) as error:
                    adapter.create_customer({"name": "Guest", "email": "guest@example.test"})
                self.assertEqual(error.exception.code, "unavailable")
                self.assertEqual(calls, [("POST", "customers", {})])

    def test_default_timeout_is_fifteen_seconds(self):
        with stub(lambda *_: response([])) as (adapter, _):
            with patch.object(adapter._opener, "open", wraps=adapter._opener.open) as send:
                adapter.find_customer({"email": "guest@example.test"})
            self.assertEqual(send.call_args.kwargs["timeout"], 15)

    def test_rolling_budget_waits_only_at_the_window_edge(self):
        for limit, seconds, settings in (
            (90, 122, {}),
            (3, 10, {"rate_limit": {"requests": 3, "seconds": 10}}),
        ):
            with self.subTest(limit=limit, seconds=seconds), stub(
                lambda *_: response([]), **settings,
            ) as (adapter, calls), patch("actdesk.adapters.easy_appointments.clock") as clock:
                now = 100

                def sleep(delay):
                    nonlocal now
                    now += delay
                    self.assertEqual(len(calls), limit)

                clock.monotonic.side_effect = lambda: now
                clock.sleep.side_effect = sleep
                contact = {"email": "guest@example.test"}
                adapter.find_customer(contact)
                now += 2
                for _ in range(limit - 1):
                    adapter.find_customer(contact)
                clock.sleep.assert_not_called()
                self.assertEqual(len(calls), limit)
                adapter.find_customer(contact)
                clock.sleep.assert_called_once_with(seconds - 2)
                self.assertEqual(len(calls), limit + 1)

    @unittest.skipUnless(find_spec("devtools"), "requires the local test-bed tools")
    def test_testbed_bootstrap_and_adapter_use_the_same_budget(self):
        from devtools.ea_testbed import api_client

        with stub(lambda *_: response([])) as (adapter, calls), patch(
            "actdesk.adapters.easy_appointments.clock",
        ) as clock:
            clock.monotonic.side_effect = [100] * 91 + [222]
            seed = api_client(os.environ["STUB_EA_URL"], os.environ["STUB_EA_TOKEN"], count_bootstrap=True)
            seed("GET", "services")
            for _ in range(90):
                adapter.find_customer({"email": "guest@example.test"})
            self.assertEqual(len(calls), 91)
            clock.sleep.assert_called_once_with(122)

    def test_budget_stays_below_native_cap_at_second_precision_boundary(self):
        now = 100.0
        starts = []

        def respond(*_):
            second = int(now)
            if not starts or second > starts[0] + 120:
                starts.clear()
            starts.append(second)
            return response([]) if len(starts) <= 100 else (429, {}, [])

        with stub(respond) as (adapter, calls), patch("actdesk.adapters.easy_appointments.clock") as clock:
            def sleep(delay):
                nonlocal now
                now += delay

            clock.monotonic.side_effect = lambda: now
            clock.sleep.side_effect = sleep
            contact = {"email": "guest@example.test"}
            for _ in range(90):
                adapter.find_customer(contact)
            now += 120
            for _ in range(11):
                adapter.find_customer(contact)
            self.assertEqual(len(calls), 101)
            clock.sleep.assert_called_once_with(2)

    def test_rate_budget_is_independent_for_different_base_urls(self):
        settings = {"rate_limit": {"requests": 1, "seconds": 10}}
        with tempfile.TemporaryDirectory() as directory, patch(
            "actdesk.adapters.easy_appointments.clock",
        ) as clock:
            clock.monotonic.return_value = 100
            with stub(lambda *_: response([]), budget_directory=directory, **settings) as (first, first_calls), stub(
                lambda *_: response([]), budget_directory=directory, **settings,
            ) as (second, second_calls):
                for adapter, calls in ((first, first_calls), (second, second_calls)):
                    self.assertIsNone(adapter.find_customer({"email": "guest@example.test"}))
                    self.assertEqual(len(calls), 1)
            clock.sleep.assert_not_called()

    def test_tool_reads_fail_fast_and_leave_twenty_requests_for_writes(self):
        with stub(lambda *_: response([])) as (adapter, calls), patch(
            "actdesk.adapters.easy_appointments.clock",
        ) as clock:
            clock.monotonic.return_value = 100
            with adapter.read_scope():
                for _ in range(70):
                    adapter.find_customer({"email": "guest@example.test"})
                with self.assertRaises(AdapterError) as refused:
                    adapter.find_customer({"email": "guest@example.test"})
                self.assertEqual((refused.exception.code, refused.exception.retry_after), ("busy", 122))
            with adapter.confirm_scope():
                for _ in range(20):
                    adapter.find_customer({"email": "guest@example.test"})
            self.assertEqual(len(calls), 90)
            clock.sleep.assert_not_called()

    def test_confirm_scope_serializes_processes_by_base_url(self):
        program = """
import json, sys
from actdesk.adapters.easy_appointments import EasyAppointments
adapter = EasyAppointments(json.loads(sys.argv[1]))
print("ready", flush=True)
sys.stdin.readline()
with adapter.confirm_scope():
    print("entered", flush=True)
"""
        with stub(lambda *_: response([])) as (adapter, _):
            directory = adapter._budget._rate_file.parent
            options = {**SETTINGS, "rate_limit": {"requests": 90, "seconds": 122,
                                                   "shared_file": f"{directory}/other-window"}}
            with subprocess.Popen([sys.executable, "-B", "-c", program, json.dumps(options)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
                try:
                    with selectors.DefaultSelector() as events:
                        events.register(child.stdout, selectors.EVENT_READ)
                        with adapter.confirm_scope():
                            self.assertTrue(events.select(timeout=2))
                            self.assertEqual(child.stdout.readline(), b"ready\n")
                            child.stdin.write(b"start\n")
                            child.stdin.flush()
                            self.assertFalse(events.select(timeout=0.1))
                        self.assertTrue(events.select(timeout=2))
                        self.assertEqual(child.stdout.readline(), b"entered\n")
                    self.assertEqual(child.wait(timeout=2), 0)
                finally:
                    if child.poll() is None:
                        child.kill()

    def test_small_budgets_keep_capacity_for_confirmations(self):
        for limit, read_capacity in ((1, 0), (9, 7), (45, 35)):
            with self.subTest(limit=limit), stub(lambda *_: response([]), rate_limit={
                "requests": limit, "seconds": 122,
            }) as (adapter, calls), patch("actdesk.adapters.easy_appointments.clock") as fake:
                fake.monotonic.return_value = 100
                with adapter.read_scope():
                    for _ in range(read_capacity):
                        adapter.find_customer({"email": "guest@example.test"})
                    with self.assertRaises(AdapterError) as refused:
                        adapter.find_customer({"email": "guest@example.test"})
                    self.assertEqual(refused.exception.code, "busy")
                with adapter.confirm_scope():
                    for _ in range(limit - read_capacity):
                        adapter.find_customer({"email": "guest@example.test"})
                self.assertEqual(len(calls), limit)
                fake.sleep.assert_not_called()

    def test_budget_waits_share_a_tool_deadline(self):
        for scope_name in ("read_scope", "confirm_scope"):
            with self.subTest(scope=scope_name), stub(lambda *_: response([]), rate_limit={
                "requests": 2, "seconds": 122,
            }) as (adapter, calls), patch("actdesk.adapters.easy_appointments.clock") as fake:
                now = 100
                fake.monotonic.side_effect = lambda: now

                def sleep(seconds):
                    nonlocal now
                    now += seconds

                fake.sleep.side_effect = sleep
                used = 1 if scope_name == "read_scope" else 2
                with getattr(adapter, scope_name)():
                    adapter.find_customer({"email": "guest@example.test"})
                    now = 109 if scope_name == "read_scope" else 231
                    adapter._budget._rate_file.write_text(f"{now - 120}\n" * used, encoding="utf-8")
                    with self.assertRaises(AdapterError) as refused:
                        adapter.find_customer({"email": "guest@example.test"})
                    self.assertEqual(refused.exception.code, "busy")
                    self.assertEqual(refused.exception.retry_after, 2)
                self.assertEqual(len(calls), 1)
                fake.sleep.assert_not_called()

    def test_confirm_lock_timeout_refuses_busy_and_body_errors_propagate(self):
        with stub(lambda *_: response([])) as (adapter, _):
            with self.assertRaisesRegex(OSError, "body failure"), adapter.confirm_scope():
                raise OSError("body failure")
            with patch("actdesk.adapters.easy_appointments.fcntl.flock",
                       side_effect=BlockingIOError), patch("actdesk.adapters.easy_appointments.clock") as fake:
                fake.monotonic.side_effect = (100, 110)
                with self.assertRaises(AdapterError) as refused, adapter.confirm_scope():
                    self.fail("Contended lock was acquired")
                self.assertEqual(refused.exception.code, "busy")
                self.assertGreater(refused.exception.retry_after, 0)

    def test_confirm_lock_lives_next_to_the_shared_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            budget = str(Path(directory) / "native-window")
            with stub(lambda *_: response([]), rate_limit={
                "requests": 90, "seconds": 122, "shared_file": budget,
            }) as (adapter, _):
                self.assertEqual(adapter._write_file.parent, Path(directory))

    def test_native_write_checkpoints_after_budget_and_before_open(self):
        events = []
        with stub(lambda *_: response([])) as (adapter, calls), patch.object(
            adapter._budget, "wait", side_effect=lambda **_: events.append("budget cleared"),
        ), patch.object(adapter._opener, "open", side_effect=SystemExit):
            with adapter.confirm_scope(), adapter.write_scope(lambda: events.append("journaled")):
                with self.assertRaises(SystemExit):
                    adapter.cancel("1")
        self.assertEqual(events, ["budget cleared", "journaled"])
        self.assertFalse(calls)

    def test_phone_only_customer_is_refused_before_native_lookup_or_creation(self):
        with stub(lambda *_: response([])) as (adapter, calls):
            for operation in (adapter.find_customer, adapter.create_customer):
                with self.assertRaises(AdapterError) as refused:
                    operation({"phone": "555-0101"})
                self.assertEqual(refused.exception.code, "email_required")
            self.assertFalse(calls)

    def test_finds_a_claimed_customer_by_phone_digits(self):
        rows = [{"id": 7, "firstName": "Pat", "lastName": "", "email": "", "phone": "555-0100"},
                {"id": 8, "firstName": "Kim", "lastName": "", "email": "k@example.test", "phone": "(555) 0101"}]
        with stub(lambda *_: response(rows)) as (adapter, calls):
            self.assertEqual(adapter.find_customer_by_phone("555 0101")["id"], "8")
            self.assertIsNone(adapter.find_customer_by_phone("5550102"))
            self.assertIsNone(adapter.find_customer_by_phone(" "))
        self.assertEqual(calls[0][2]["q"], ["555 0101"])
        self.assertEqual(len(calls), 2)

    def test_day_rows_bounds_future_records_where_the_api_supports_till(self):
        day = date.today() + timedelta(days=2)
        current = {"start": f"{day} 23:45:00", "end": f"{day + timedelta(days=1)} 00:15:00"}
        future = {"start": f"{day + timedelta(days=3)} 12:00:00", "end": f"{day + timedelta(days=3)} 12:30:00"}

        def respond(path, query):
            if query.get("till") == [str(day + timedelta(days=1))] or query["page"] == ["11"]:
                return response([current])
            return response([future] * 100)

        with stub(respond) as (adapter, calls):
            for path in ("appointments", "blocked_periods"):
                self.assertEqual([row for row, _ in adapter._day_rows(path, day)], [current])
            self.assertEqual(len(calls), 2)

    def test_two_processes_share_the_rolling_budget_for_the_same_url(self):
        program = """
import json
import sys
from unittest.mock import patch
from actdesk.adapters.easy_appointments import EasyAppointments

settings, now, count = json.loads(sys.argv[1])
with patch("actdesk.adapters.easy_appointments.clock") as clock:
    def sleep(delay):
        global now
        now += delay
    clock.monotonic.side_effect = lambda: now
    clock.sleep.side_effect = sleep
    adapter = EasyAppointments(settings)
    for _ in range(count):
        adapter.find_customer({"email": "guest@example.test"})
    print(json.dumps([args.args[0] for args in clock.sleep.call_args_list]))
"""
        for default in (True, False):
            with self.subTest(default=default), tempfile.TemporaryDirectory() as directory, stub(
                lambda *_: response([]),
                budget_directory=directory,
            ) as (_, calls):
                budget_file = Path(directory) / "budget"
                limit, seconds = (90, 122) if default else (3, 10)
                options = SETTINGS if default else {
                    **SETTINGS, "rate_limit": {"requests": limit, "seconds": seconds, "shared_file": str(budget_file)},
                }
                for index, waits in enumerate(([], [seconds - 2])):
                    child = subprocess.run(
                        [sys.executable, "-B", "-c", program, json.dumps([options, 100 + 2 * index, limit if not index else 1])],
                        env={**os.environ, "TMPDIR": directory, "STUB_EA_TOKEN": f"stub-token-{index}"},
                        capture_output=True, text=True, timeout=5,
                    )
                    self.assertEqual(child.returncode, 0, child.stderr)
                    self.assertEqual(json.loads(child.stdout), waits)
                self.assertEqual(len(calls), limit + 1)
                files = list(Path(directory).iterdir())
                self.assertEqual(len(files), 1)
                if not default:
                    self.assertEqual(files, [budget_file])
                self.assertNotIn("stub-token", files[0].name + files[0].read_text())

    def test_invalid_rate_limits_are_refused(self):
        for rate in ([], {}, {"requests": 0, "seconds": 10}, {"requests": True, "seconds": 10},
                     {"requests": 2.5, "seconds": 10}, {"requests": 10, "seconds": 0},
                     {"requests": 10, "seconds": float("inf")}, {"requests": 10, "seconds": float("nan")},
                     {"requests": 10, "seconds": 10, "shared_file": ""}):
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, "rate_limit"):
                with stub(lambda *_: response([]), rate_limit=rate):
                    self.fail("invalid rate limit was accepted")

    def test_429_honors_retry_after_once(self):
        for delays, expected_calls, expected_sleep, succeeds in (
            (["0", None], 2, [0], True),
            (["10", "1"], 2, [10], False),
            ([" 0010 ", None], 2, [10], True),
            (["11"], 1, [], False),
            (["9" * 200], 1, [], False),
            (["invalid"], 1, [], False),
            (["Wed, 21 Oct 2015 07:28:00 GMT", None], 1, [], False),
        ):
            replies = deque(delays)

            def respond(*_):
                delay = replies.popleft()
                return response([]) if delay is None else (429, {"Retry-After": delay}, {})

            with self.subTest(delays=delays), stub(respond) as (adapter, calls):
                with patch("time.sleep") as wait:
                    if succeeds:
                        self.assertIsNone(adapter.find_customer({"email": "guest@example.test"}))
                    else:
                        with self.assertRaises(AdapterError) as error:
                            adapter.find_customer({"email": "guest@example.test"})
                        self.assertEqual(error.exception.code, "unavailable")
                self.assertEqual([args.args[0] for args in wait.call_args_list], expected_sleep)
                self.assertEqual(len(calls), expected_calls)

    def test_availability_catalog_is_cached_for_sixty_seconds_per_instance(self):
        routes = {"services": [service()], "providers": [{"id": 1, "services": [1], "timezone": "UTC"}]}
        with stub(lambda path, _: response(routes[path])) as (adapter, calls):
            with patch("time.monotonic", return_value=0) as clock:
                adapter._current_catalog()
                clock.return_value = 59.9
                adapter._current_catalog()
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][2]["length"], ["100"])
                with stub(lambda path, _: response(routes[path])) as (other, other_calls):
                    other._current_catalog()
                    self.assertEqual(len(other_calls), 1)
                clock.return_value = 60
                adapter._current_catalog()
                self.assertEqual(len(calls), 2)

    def test_service_prices_refresh_when_the_desk_reuses_an_adapter(self):
        catalog = [service()]
        providers = [{"id": 1, "services": [1], "timezone": "UTC"}]
        with stub(lambda path, _: response(catalog if path == "services" else providers)) as (adapter, _):
            self.assertEqual(adapter.services()[0]["price_cents"], 4000)
            catalog[0] = service(price=43)
            self.assertEqual(adapter.services()[0]["price_cents"], 4300)

    def test_customer_bookings_pages_filters_and_keeps_deleted_provider(self):
        base = {"start": "2020-01-01 12:00:00", "end": "2020-01-01 12:30:00",
                "serviceId": 1, "providerId": 8, "customerId": 2, "status": "Booked"}

        def respond(path, query):
            if path == "providers":
                return response([])
            self.assertEqual(query["customerId"], ["2"])
            if query["page"] == ["1"]:
                return response([{**base, "id": index, "customerId": 3} for index in range(100)])
            return response([{**base, "id": 101}, {**base, "id": 102, "status": "Confirmed"}])

        with stub(respond) as (adapter, calls):
            self.assertEqual(adapter.customer_bookings("2"), [{
                "reference": "101", "customer": "2", "staff": "", "service": "1", "live": True,
                "start": "2020-01-01T12:00:00+00:00", "end": "2020-01-01T12:30:00+00:00",
            }])
        self.assertEqual([query["length"] for _, _, query in calls], [["100"], ["100"], ["100"]])

    def test_only_literal_loopback_allows_http(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("actdesk.adapters.easy_appointments.gettempdir", return_value=directory))
        for url in ("http://localhost", "http://127.0.0.2", "http://example.test",
                    "http://[::ffff:127.0.0.1]"):
            with self.subTest(url=url), patch.dict(os.environ, {"STUB_EA_URL": url, "STUB_EA_TOKEN": "stub"}):
                with self.assertRaises(ValueError):
                    EasyAppointments(SETTINGS)
        for url in ("http://127.0.0.1", "http://[::1]", "https://example.test"):
            with self.subTest(url=url), patch.dict(os.environ, {"STUB_EA_URL": url, "STUB_EA_TOKEN": "stub"}):
                EasyAppointments(SETTINGS)

    def test_private_services_are_hidden_from_catalog_and_availability(self):
        routes = {"services": [service(), service(id=2, isPrivate=True)], "services/2": service(id=2, isPrivate=True),
                  "providers": [{"id": 1, "services": [1, 2], "timezone": "UTC"}], "availabilities": ["12:00"]}
        with stub(lambda path, _: response(routes[path])) as (adapter, _):
            self.assertEqual([row["id"] for row in adapter.services()], ["1"])
            day = (date.today() + timedelta(days=2)).isoformat()
            self.assertEqual(adapter.open_times("2", None, [day]), [])

    def test_move_uses_fresh_service_duration_while_catalog_is_cached(self):
        day = date.today() + timedelta(days=2)
        slot = {"staff": "1", "service": "1", "start": f"{day}T12:00:00+00:00"}
        routes, writes = routes_for_write(day), []
        with stub(lambda path, _: routes[path], writes=writes) as (adapter, _):
            self.assertEqual(adapter.services()[0]["minutes"], 30)
            routes["services"] = response([service(duration=50)])
            adapter.move("1", slot)
            self.assertEqual(writes[0]["end"], f"{day} 12:50:00")
            with adapter.read_scope():
                self.assertEqual(adapter.services()[0]["minutes"], 30)

    def test_ignoring_does_not_page_past_history_and_respects_a_spanning_unavailability(self):
        day = date.today() + timedelta(days=2)
        slot = {"staff": "1", "service": "1", "start": f"{day}T12:00:00+00:00"}
        overlapping = {**slot, "start": f"{day}T12:15:00+00:00"}
        routes = routes_for_write(day)
        appointment = {**routes["appointments/1"][2], "start": f"{day} 12:00:00", "end": f"{day} 12:30:00"}
        routes["appointments/1"] = response(appointment)
        routes["availabilities"] = response(["12:30", "12:45", "13:00"])
        work = {"start": "09:00", "end": "17:00", "breaks": []}
        routes["providers"][2][0]["settings"] = {
            "workingPlan": dict.fromkeys(("monday", "tuesday", "wednesday", "thursday",
                                         "friday", "saturday", "sunday"), work),
        }
        routes["working_plan_exceptions"] = response([])
        routes["settings/book_advance_timeout"] = response({"value": "0"})
        routes["settings/future_booking_limit"] = response({"value": "90"})
        past = {**appointment, "start": "2020-01-01 08:00:00", "end": "2020-01-01 09:00:00"}
        spanning = {**past, "start": f"{day - timedelta(days=2)} 08:00:00", "end": f"{day} 12:10:00"}
        collections = {"appointments": [appointment], "unavailabilities": [spanning], "blocked_periods": []}

        def respond(path, query):
            if path not in collections:
                return routes[path]
            current = collections[path]
            if query.get("date") == [str(day)] or query.get("q") == [str(day)]:
                return response(current)
            if query["page"] == ["2"]:
                return response(current if query["sort"] == ["+id"] else [past])
            if query["sort"][0].startswith("-end"):
                return response(current + [past] * (100 - len(current)))
            return response([past] * 100)

        with stub(respond) as (adapter, calls):
            options = adapter.open_times("1", "1", [str(day)], ignoring="1")
            self.assertNotIn(slot, options)
            self.assertIn(overlapping, options)
            read_pages = [(path, query["page"]) for _, path, query in calls if path in collections]
            self.assertEqual(read_pages, [(path, ["1"]) for path in collections])

    def test_book_and_move_refuse_service_made_private_or_removed_after_catalog_read(self):
        day = date.today() + timedelta(days=2)
        slot = {"staff": "1", "service": "1", "start": f"{day}T12:00:00+00:00"}
        for current in ([service(isPrivate=True)], []):
            for operation in ("book", "move"):
                with self.subTest(catalog=current, operation=operation):
                    routes, writes = routes_for_write(day), []
                    with stub(lambda path, _: routes[path], writes=writes) as (adapter, _):
                        self.assertEqual(adapter.services()[0]["minutes"], 30)
                        routes["services"] = response(current)
                        with self.assertRaises(AdapterError) as error:
                            if operation == "book":
                                adapter.book(slot, "2", "marker")
                            else:
                                adapter.move("1", slot)
                        self.assertEqual(error.exception.code, "conflict")
                        self.assertEqual(writes, [])

    def test_invalid_customer_id_is_rejected_before_contacting_system(self):
        def respond(path, _):
            routes = {"services/1": service(), "providers": [], "appointments": []}
            return response(routes[path])

        with stub(respond) as (adapter, calls):
            day = (date.today() + timedelta(days=2)).isoformat()
            slot = {"staff": "1", "service": "1", "start": f"{day}T12:00:00+00:00"}
            max_digits = get_int_max_str_digits()
            invalid_ids = ("guest", "1" * (max_digits + 1)) if max_digits else ("guest",)
            for invalid in invalid_ids:
                for call in (lambda: adapter.book(slot, invalid, "marker"), lambda: adapter.customer_bookings(invalid)):
                    with self.assertRaises(AdapterError) as error:
                        call()
                    self.assertEqual(error.exception.code, "rejected")
            self.assertEqual(calls, [])

    @unittest.skipUnless(find_spec("devtools"), "requires the local test-bed tools")
    def test_testbed_mysql_uses_tmpfs(self):
        from devtools.ea_testbed import COMPOSE

        mysql = COMPOSE.split("\n  mysql:\n", 1)[1].split("\nnetworks:", 1)[0]
        self.assertIn("    tmpfs:\n      - /var/lib/mysql", mysql)
        self.assertNotIn("db:/var/lib/mysql", mysql)
