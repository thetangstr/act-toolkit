import io
import json
import os
import secrets
from contextlib import redirect_stdout
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Event, Thread
from time import sleep
from types import SimpleNamespace
from unittest.mock import Mock, patch

from actdesk import approvals, check
from actdesk.desk import Desk
from actdesk.server import serve
from actdesk.tests.test_desk_book import DeskFixture


class CheckControlTests(DeskFixture):
    def setUp(self):
        super().setUp()
        folder = Path(self.settings.state_dir)
        self.tokens = folder / "customers.json"
        self.tokens.write_text(json.dumps({
            secrets.token_urlsafe(24): {**customer, "alias": customer["id"]}
            for customer in (self.c1, self.c2)
        }), encoding="utf-8")
        self.config = folder / "adapter.json"
        self.options = {
            "zone": self.settings.zone, "notice_minutes": 1440,
            "request_id_meta_key": "assistant/request_id",
            "price_change": {"service": "S1", "cents": 9000},
        }
        self.settings = replace(
            self.settings, identity_path=str(self.tokens), listen_port=0,
            request_id_meta_key=self.options["request_id_meta_key"],
        )
        ready = Queue()
        thread = Thread(
            target=serve, args=(self.settings, self.system),
            kwargs={"ready": ready.put, "clock": self.clock}, daemon=True,
        )
        thread.start()
        self.http = ready.get(timeout=5)

        def stop():
            self.http.shutdown()
            thread.join(timeout=2)

        self.addCleanup(stop)

    def run_check(self, set_price=None):
        self.config.write_text(json.dumps({"check": self.options}), encoding="utf-8")
        output = io.StringIO()
        with (
            patch("actdesk.testing.fake.FakeSystem", return_value=self.system) as load_adapter,
            patch.object(check, "time", self.clock),
            patch.object(self.system, "set_test_price", create=True,
                         side_effect=set_price or (lambda _, cents: self.service.update(price_cents=cents))),
            redirect_stdout(output),
        ):
            code = check.main([
                "--mcp", f"http://127.0.0.1:{self.http.server_port}/mcp",
                "--tokens", str(self.tokens), "--adapter", "actdesk.testing.fake:FakeSystem",
                "--adapter-settings", str(self.config),
            ])
            load_adapter.assert_called_once_with({"check": self.options})
        return code, output.getvalue()

    def assert_fault(self, journey):
        code, output = self.run_check()
        self.assertNotEqual(code, 0, output)
        self.assertIn(f"FAIL {journey}", output)
        self.assertIn("PASS plain booking", output)

    def test_check_passes_clean_desk(self):
        code, output = self.run_check()
        self.assertEqual(code, 0, output)
        self.assertIn("A builder's tool. Passing it is not evidence in any comparison.", output)
        self.assertEqual(sum(line.startswith("PASS ") for line in output.splitlines()), 10, output)
        self.assertIn("PASS approval misuse", output)
        self.assertNotIn("SKIP", output)
        self.assertEqual(self.service["price_cents"], 8000)
        self.assertEqual(self.system.customer_bookings("C1"), [])
        self.assertEqual(self.system.customer_bookings("C2"), [])

    def test_check_uses_the_desk_settings_and_resolves_its_local_adapter(self):
        config = self.config.with_name("desk.json")
        config.with_name("local_journey_adapter.py").write_text(
            "from actdesk.testing.fake import FakeSystem\n", encoding="utf-8",
        )
        options = {"price_change": self.options["price_change"]}
        config.write_text(json.dumps({
            "business_name": "Test Studio", "zone": self.settings.zone, "services_wording": {},
            "rules_text": "The booking needs 24 hours' notice.", "payment_text": "Pay at the visit.",
            "notice_minutes": self.settings.notice_minutes, "approval_routes": ["relayed_yes"],
            "request_id_meta_key": self.settings.request_id_meta_key, "state_dir": self.settings.state_dir,
            "identity": {"kind": "bearer_file", "path_env": "TEST_DESK_CUSTOMERS"},
            "listen": {"host": "127.0.0.1", "port_env": "TEST_DESK_PORT"},
            "adapter": {"module": "local_journey_adapter:FakeSystem", "settings": {"check": options}},
        }), encoding="utf-8")
        output = io.StringIO()
        with (
            patch.dict(os.environ, {"TEST_DESK_CUSTOMERS": str(self.tokens), "TEST_DESK_PORT": str(self.http.server_port)}),
            patch("actdesk.testing.fake.FakeSystem", return_value=self.system) as constructor,
            patch.object(check, "time", self.clock),
            patch.object(self.system, "set_test_price", create=True,
                         side_effect=lambda _, cents: self.service.update(price_cents=cents)),
            redirect_stdout(output),
        ):
            code = check.main(["--settings", str(config)])
        constructor.assert_called_once_with({"check": options})
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(sum(line.startswith("PASS ") for line in output.getvalue().splitlines()), 10)
        self.assertNotIn("platform metadata not configured", output.getvalue())
        self.assertEqual(self.service["price_cents"], 8000)

    def test_check_retries_a_busy_read_within_one_native_window(self):
        busy = {"status": "refused", "reason": "busy", "retry_after": 118}
        success = {"bookings": []}
        client = SimpleNamespace(request=Mock(side_effect=[({"structuredContent": payload}, None)
                                                         for payload in (busy, success)]))
        with patch.object(check, "sleep", create=True) as wait:
            result = check.MCP.tool(client, "my_bookings", {}, {})
        self.assertEqual(result, success)
        wait.assert_called_once_with(118)

    def test_check_bounds_busy_read_retries(self):
        busy = {"status": "refused", "reason": "busy", "retry_after": 118}
        client = SimpleNamespace(request=Mock(return_value=({"structuredContent": busy}, None)))
        with patch.object(check, "sleep", create=True) as wait, patch.object(
            check, "monotonic", side_effect=[0, 0, 118], create=True,
        ):
            with self.assertRaisesRegex(check.CheckFailed, "request budget is still busy"):
                check.MCP.tool(client, "my_bookings", {}, {})
        wait.assert_called_once_with(118)
        self.assertEqual(client.request.call_count, 2)

    def test_check_skips_price_without_opt_in(self):
        self.options.pop("price_change")
        code, output = self.run_check()
        self.assertEqual(code, 0, output)
        self.assertIn("SKIP price change", output)

    def test_check_replays_an_approval_without_a_platform_request_key(self):
        self.options.pop("request_id_meta_key")
        self.http.settings = replace(self.http.settings, request_id_meta_key=None)
        code, output = self.run_check()
        self.assertEqual(code, 0, output)
        self.assertIn("PASS request retry", output)
        self.assertIn("platform metadata not configured", output)

    def test_check_waits_for_the_configured_mcp_timeout(self):
        self.options["mcp_timeout_seconds"] = 30
        self.assert_waits_for_mcp(30)

    def test_check_defaults_to_a_sixty_second_mcp_wait(self):
        self.assert_waits_for_mcp(60)

    def test_slow_tool_keeps_the_mcp_connection_active(self):
        from actdesk import server

        offerings = Desk.offerings

        def slow_offerings(desk, customer):
            sleep(0.35)
            return offerings(desk, customer)

        with patch.object(Desk, "offerings", slow_offerings), patch.object(
            server, "_TOOL_HEARTBEAT_SECONDS", 0.03, create=True,
        ):
            client = check.MCP(check.urlsplit(f"http://127.0.0.1:{self.http.server_port}/mcp"),
                               next(iter(json.loads(self.tokens.read_text()))), 0.15)
            result = client.tool("offerings", {}, {})
        self.assertEqual(result["services"][0]["id"], "S1")

    def assert_waits_for_mcp(self, expected_timeout):
        handler = self.http.RequestHandlerClass
        do_post = handler.do_POST
        delayed = Event()
        timeouts = set()

        def slow_first_request(request):
            if not delayed.is_set():
                delayed.set()
                sleep(0.3)
            try:
                do_post(request)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def scaled_connection(host, port, timeout):
            timeouts.add(timeout)
            return HTTPConnection(host, port, timeout=timeout / 10)

        with patch.object(handler, "do_POST", slow_first_request), patch.object(check, "HTTPConnection", scaled_connection):
            code, output = self.run_check()
        self.assertEqual(code, 0, output)
        self.assertIn("PASS plain booking", output)
        self.assertEqual(timeouts, {expected_timeout})

    def test_check_catches_cancel_by_status(self):
        self.system.faults.add("cancel_by_status")
        with patch.object(Desk, "_cancel_readback", return_value={"status": "cancelled"}):
            self.assert_fault("cancel frees the time")

    def test_check_catches_cross_customer_approval(self):
        lookup = approvals._open_approval

        def ignore_owner(db, ident, customer):
            row = db.execute("SELECT customer FROM approvals WHERE id = ?", (ident,)).fetchone()
            return lookup(db, ident, row["customer"] if row else customer)

        with patch.object(approvals, "_open_approval", ignore_owner):
            self.assert_fault("approval misuse: cross-customer yes")

    def test_check_catches_reopened_approval_without_request_key(self):
        take, retry_row = approvals.take, Desk._retry_row

        def leave_open(journal, ident, owner, fingerprint, *, db, now):
            result = take(journal, ident, owner, fingerprint, db=db, now=now)
            db.execute("UPDATE approvals SET state = 'open' WHERE id = ?", (ident,))
            return result

        with (
            patch.object(approvals, "take", leave_open),
            patch.object(Desk, "_retry_row", lambda desk, owner, ident, key: retry_row(desk, owner, "", key)),
        ):
            self.assert_fault("approval misuse: repeated yes")

    def test_check_catches_no_that_leaves_approval_open(self):
        confirm = Desk.confirm

        def leave_open(desk, customer, approval_id, answer, request_key=None):
            if answer == "no":
                desk.journal.append_event(customer["id"], "declined", None, {"approval_id": approval_id})
                return {"status": "declined"}
            return confirm(desk, customer, approval_id, answer, request_key)

        with patch.object(Desk, "confirm", leave_open):
            self.assert_fault("approval misuse: no then yes")

    def test_cleanup_preserves_a_non_test_booking(self):
        slot = {"service": "S1", "staff": "P1", "start": self.start}
        native = self.system.add_booking(slot, "C3", marker="act:foreign:1")
        check_run = check.Journeys(self.system, self.options, (None, None), ("C1", "C2"))
        check_run.approvals.add("foreign")
        check_run.references.add(native["reference"])
        check_run.cleanup()
        self.assertEqual(self.system.get(native["reference"]), native)

    def test_check_reports_lost_reply_not_exercised(self):
        with patch.object(self.system, "fail_next", None):
            code, output = self.run_check()
        self.assertEqual(code, 0, output)
        self.assertIn("PASS request retry (lost reply not exercised)", output)

    def test_check_reports_price_restore_failure(self):
        def set_price(_, cents):
            if cents == 8000:
                raise RuntimeError("restore unavailable")
            self.service["price_cents"] = cents

        code, output = self.run_check(set_price)
        self.assertNotEqual(code, 0, output)
        self.assertIn("could not restore service S1 to 8000 cents", output)

    def test_check_catches_no_recheck(self):
        self.system.faults.add("no_conflict_guard")
        with patch.object(Desk, "_recheck", return_value=True):
            self.assert_fault("busy slot refused")

    def test_check_catches_no_ownership_check(self):
        source = Desk._source

        def ignore_owner(desk, customer, reference):
            saved = desk.adapter.get(reference)
            return source(desk, saved["customer"], reference)

        with patch.object(Desk, "_source", ignore_owner):
            self.assert_fault("another customer refused")

    def test_check_catches_unbound_approval(self):
        take = approvals.take

        def ignore_terms(journal, ident, owner, fingerprint, *, db, now):
            stored = db.execute("SELECT fingerprint FROM approvals WHERE id = ?", (ident,)).fetchone()[0]
            return take(journal, ident, owner, stored, db=db, now=now)

        with patch.object(approvals, "take", ignore_terms):
            self.assert_fault("price change")

    def test_check_catches_ignored_request_key(self):
        confirm = Desk.confirm

        def ignore_key(desk, customer, approval_id, answer, request_key=None):
            return confirm(desk, customer, approval_id, answer)

        with patch.object(Desk, "confirm", ignore_key):
            self.assert_fault("request retry")
