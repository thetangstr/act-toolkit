import json
import os
import secrets
import selectors
import shutil
import socketserver
import subprocess
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Thread
from time import monotonic
from unittest.mock import patch
from zoneinfo import ZoneInfo

from actdesk.journal import Journal
from actdesk.server import serve
from actdesk.settings import load_settings
from actdesk.terms import fingerprint
from actdesk.tests.test_desk_book import DeskFixture


BUILTIN_TOOLS = {"offerings", "availability", "my_bookings", "quote", "confirm", "status"}


class MailSink(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 test SMTP ready\r\n")
        while command := self.rfile.readline():
            verb = command.split(maxsplit=1)[0].upper()
            if verb == b"QUIT":
                self.wfile.write(b"221 Goodbye\r\n")
                return
            if verb == b"DATA":
                self.wfile.write(b"354 Send data\r\n")
                lines = []
                while line := self.rfile.readline():
                    if line == b".\r\n":
                        break
                    lines.append(line)
                self.server.messages.put(b"".join(lines))
            self.wfile.write(b"250 OK\r\n")


class ServerTests(DeskFixture):
    def setUp(self):
        super().setUp()
        self.directory = Path(self.settings.state_dir)
        self.identity_file = self.directory / "identities.json"
        self.state_dir = self.directory / "journal"
        self.identity_value = secrets.token_urlsafe(24)
        self.identity = {"alias": "visitor", "name": "Visitor", "email": self.c1["email"], "phone": ""}
        self.identity_file.write_text(json.dumps({self.identity_value: self.identity}), encoding="utf-8")
        self.settings = replace(
            self.settings, state_dir=str(self.state_dir), listen_port=0,
            identity_path=str(self.identity_file), request_id_meta_key="example/request_id",
        )
        self.session = None
        self.sequence = 0

    def start_http(self, adapter=None):
        ready = Queue()
        thread = Thread(
            target=serve, args=(self.settings, self.system if adapter is None else adapter),
            kwargs={"ready": ready.put, "clock": self.clock}, daemon=True,
        )
        thread.start()
        server = ready.get(timeout=5)
        self.port = server.server_port

        def stop():
            server.shutdown()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())

        self.addCleanup(stop)

    def request(self, method, params=None, *, authenticated=True, notify=False):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.identity_value
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        self.sequence += 1
        request = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            request["id"] = self.sequence
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request("POST", "/mcp", json.dumps(request), headers=headers)
            response = connection.getresponse()
            data = response.read()
            return response.status, response.getheader("Mcp-Session-Id"), json.loads(data) if data else None
        finally:
            connection.close()

    def initialize(self):
        code, self.session, data = self.request("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(code, 200)
        self.assertFalse(self.session is not None, "stateless MCP must omit the session header")
        self.assertEqual(data["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.request("notifications/initialized", notify=True)[0], 202)

    def tool(self, name, arguments=None, request_id=None):
        params = {"name": name, "arguments": arguments or {}}
        if request_id is not None:
            params["_meta"] = {"example/request_id": request_id}
        code, _, data = self.request("tools/call", params)
        self.assertEqual(code, 200)
        self.assertIn("result", data)
        result = data["result"]
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        return result["structuredContent"]

    def book_http(self, start=None, request_id=None):
        quote = self.tool("quote", {"service": "S1", "start": start or self.start})
        args = {"approval_id": quote["approval_id"], "answer": "yes"}
        booked = self.tool("confirm", args, request_id)
        self.assertEqual(booked["status"], "booked")
        return booked

    def config(self, **overrides):
        values = {
            "business_name": "Test Studio", "zone": "Europe/Lisbon",
            "services_wording": {"S1": "First visit"}, "rules_text": "Give 24 hours' notice.",
            "payment_text": "Pay at the visit.", "notice_minutes": 1440,
            "identity": {"kind": "bearer_file", "path_env": "ACTDESK_TEST_IDENTITIES"},
            "approval_routes": ["relayed_yes"], "state_dir": str(self.state_dir),
            "listen": {"host": "127.0.0.1", "port_env": "ACTDESK_TEST_PORT"},
            "adapter": {"module": "demo_adapter:connect", "settings": {}},
        }
        file = self.directory / "desk.json"
        file.write_text(json.dumps({**values, **overrides}), encoding="utf-8")
        env = {"ACTDESK_TEST_IDENTITIES": str(self.identity_file), "ACTDESK_TEST_PORT": "0"}
        return file, env

    def start_cli(self, toolkit, *, read_only=False):
        config, env = self.config()
        (self.directory / "demo_adapter.py").write_text(
            "from time import time\n"
            "from actdesk.testing.fake import FakeSystem\n"
            "system = FakeSystem([{'id': 'S1', 'name': 'First visit', 'minutes': 50, 'price_cents': 8000, "
            "'currency': 'USD', 'staff': ['P1']}], {'P1': ('09:00', '13:00')}, 'Europe/Lisbon', time)\n"
            "system.create_customer({'name': 'Visitor', 'email': 'c1@example.test'})\n"
            "def connect(settings):\n"
            "    return system\n",
            encoding="utf-8",
        )
        child_env = {**os.environ, **env, "PYTHONPATH": str(toolkit)}
        if read_only:
            child_env.pop("PYTHONDONTWRITEBYTECODE", None)
        else:
            child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        started = monotonic()
        process = subprocess.Popen(
            [sys.executable, "-m", "actdesk", "--settings", str(config)],
            cwd=toolkit, env=child_env,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            process.stdout.close()

        self.addCleanup(stop)
        self.assertIsNotNone(process.stdout)
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            self.assertTrue(selector.select(timeout=9), "the CLI did not announce readiness")
        self.port = int(process.stdout.readline().decode().strip().rsplit(":", 1)[1].split("/")[0])
        self.assertLess(monotonic() - started, 10)

    def test_starts_under_10s(self):
        self.start_cli(Path(__file__).resolve().parents[2])
        self.initialize()

    def test_401_without_token(self):
        self.start_http()
        self.assertEqual(self.request("initialize", authenticated=False)[0], 401)
        self.assertEqual(self.request("tools/list", authenticated=False)[0], 401)

    def test_401_for_a_revoked_identity_and_accepts_a_fresh_one(self):
        self.start_http()
        self.initialize()
        fresh = secrets.token_urlsafe(24)
        self.identity_file.write_text(json.dumps({fresh: self.identity}), encoding="utf-8")

        self.assertEqual(self.request("tools/list")[0], 401)
        self.identity_value = fresh
        self.assertEqual(self.request("tools/list")[0], 200)

    def test_tools_list_names_and_annotations(self):
        expected = {
            "offerings": {"readOnlyHint": True, "openWorldHint": False},
            "availability": {"readOnlyHint": True, "openWorldHint": False},
            "my_bookings": {"readOnlyHint": True, "openWorldHint": False},
            "confirm": {"readOnlyHint": False, "destructiveHint": True,
                        "idempotentHint": True, "openWorldHint": False},
            "status": {"readOnlyHint": True, "openWorldHint": False},
        }
        for customers, quote_annotations in (
            ("create", {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}),
            ("existing_only", {"readOnlyHint": True, "openWorldHint": False}),
        ):
            with self.subTest(customers=customers):
                self.settings = replace(self.settings, customers=customers)
                self.session = None
                self.start_http()
                self.initialize()

                code, _, data = self.request("tools/list")

                self.assertEqual(code, 200)
                tools = data["result"]["tools"]
                self.assertEqual({entry["name"] for entry in tools}, BUILTIN_TOOLS)
                self.assertTrue(all(entry["inputSchema"]["type"] == "object" for entry in tools))
                self.assertEqual({entry["name"]: entry.get("annotations") for entry in tools},
                                 {**expected, "quote": quote_annotations})

    def http(self, method, path, headers=None, body=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request(method, path, body, headers=headers or {})
            response = connection.getresponse()
            return response.status, {name.lower(): value for name, value in response.getheaders()}, response.read()
        finally:
            connection.close()

    def webmcp_tools(self, path="/webmcp.js"):
        code, headers, script = self.http("GET", path)
        self.assertEqual(code, 200)
        self.assertEqual(headers["content-type"], "text/javascript; charset=utf-8")
        lines = (line.strip() for line in script.decode().splitlines())
        line = next(line for line in lines if line.startswith("const tools = "))
        return script.decode(), json.loads(line.removeprefix("const tools = ").removesuffix(";"))

    def test_webmcp_script_lists_exactly_the_desks_tools(self):
        (self.directory / "webmcp_extension.py").write_text(
            "def register(desk):\n"
            "    return [{'name': 'room', 'description': 'Show the room', 'inputSchema': {'type': 'object'},\n"
            "             'annotations': {'readOnlyHint': True, 'untrustedContentHint': True},\n"
            "             'handler': lambda customer: {'room': 'A'}}]\n",
            encoding="utf-8",
        )
        config, env = self.config(extensions="webmcp_extension", customers="create",
                                  allowed_origins=["https://shop.example"])
        self.settings = load_settings(str(config), env)
        self.start_http()

        script, tools = self.webmcp_tools()
        _, _, data = self.request("tools/list")

        listed = {entry["name"]: entry for entry in data["result"]["tools"]}
        self.assertEqual([tool["name"] for tool in tools], list(listed))
        self.assertEqual(set(listed), BUILTIN_TOOLS | {"room"})
        for tool in tools:
            with self.subTest(tool=tool["name"]):
                entry = listed[tool["name"]]
                self.assertEqual(tool["description"], entry["description"])
                self.assertEqual(tool["inputSchema"], entry["inputSchema"])
                self.assertEqual(tool["annotations"]["readOnlyHint"], entry["annotations"]["readOnlyHint"])
                self.assertEqual(tool["annotations"]["untrustedContentHint"], tool["name"] == "room")
        self.assertIn("document.modelContext", script)
        self.assertIn('new URL("/mcp", document.currentScript.src)', script)

    def test_webmcp_marks_confirm_consequential(self):
        self.settings = replace(self.settings, allowed_origins=("https://shop.example",))
        self.start_http()
        _, tools = self.webmcp_tools()
        self.assertEqual({tool["name"] for tool in tools if tool["annotations"]["consequentialHint"]}, {"confirm"})
        self.assertEqual({tool["name"] for tool in tools if tool["annotations"]["readOnlyHint"]},
                         BUILTIN_TOOLS - {"confirm"})

    def test_webmcp_script_is_served_only_when_an_origin_is_listed(self):
        self.start_http()
        code, headers, body = self.http("GET", "/webmcp.js")
        self.assertEqual((code, body), (404, b""))
        self.assertNotIn("content-type", headers)

    def test_webmcp_script_ignores_a_query_string(self):
        self.settings = replace(self.settings, allowed_origins=("https://shop.example",))
        self.start_http()
        script, tools = self.webmcp_tools()
        self.assertEqual(self.webmcp_tools("/webmcp.js?v=2"), (script, tools))
        for path in ("/webmcp.jsx", "//shop.example/webmcp.js", "/webmcp.js/"):
            self.assertEqual(self.http("GET", path)[0], 404)

    def preflight(self, origin):
        return self.http("OPTIONS", "/mcp", {
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        })

    def page_call(self, origin):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "offerings", "arguments": {}}})
        return self.http("POST", "/mcp", {
            "Origin": origin, "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + self.identity_value,
        }, body)

    def test_cors_allows_only_configured_origins(self):
        self.settings = replace(self.settings, allowed_origins=("https://shop.example",))
        self.start_http()

        code, headers, _ = self.preflight("https://shop.example")
        self.assertEqual(code, 204)
        self.assertEqual(headers["access-control-allow-origin"], "https://shop.example")
        self.assertIn("POST", headers["access-control-allow-methods"])
        self.assertIn("content-type", headers["access-control-allow-headers"].lower())
        self.assertEqual(headers["vary"], "Origin")
        code, headers, body = self.page_call("https://shop.example")
        self.assertEqual(code, 200)
        self.assertEqual(headers["access-control-allow-origin"], "https://shop.example")
        self.assertEqual(json.loads(body)["result"]["structuredContent"]["business_name"], "Test Studio")

        for origin in ("https://evil.example", "https://shop.example.evil.example", "null"):
            with self.subTest(origin=origin):
                for code, headers, _ in (self.preflight(origin), self.page_call(origin)):
                    self.assertEqual(code, 403)
                    self.assertNotIn("access-control-allow-origin", headers)

    def test_cors_defaults_to_same_origin_only(self):
        self.start_http()
        for code, headers, _ in (self.preflight("https://shop.example"), self.page_call("https://shop.example")):
            self.assertEqual(code, 403)
            self.assertNotIn("access-control-allow-origin", headers)
        code, headers, _ = self.page_call(f"http://127.0.0.1:{self.port}")
        self.assertEqual(code, 200)
        self.assertNotIn("access-control-allow-origin", headers)

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_webmcp_script_registers_and_calls_through_a_stub_model_context(self):
        self.settings = replace(self.settings, allowed_origins=("https://shop.example",))
        self.start_http()
        _, _, script = self.http("GET", "/webmcp.js")
        for mode in ("document", "navigator"):
            with self.subTest(mode=mode):
                result = subprocess.run(
                    ["node", str(Path(__file__).with_name("webmcp_stub.js"))],
                    input=json.dumps({"script": script.decode(), "src": f"http://127.0.0.1:{self.port}/webmcp.js",
                                      "mode": mode, "token": self.identity_value}),
                    capture_output=True, text=True, timeout=20, check=True,
                )
                seen = json.loads(result.stdout)
                self.assertEqual(set(seen["names"]), BUILTIN_TOOLS)
                self.assertEqual(seen["consequential"], ["confirm"])
                self.assertEqual(seen["endpoints"], [f"http://127.0.0.1:{self.port}/mcp"])
                self.assertEqual(seen["offerings"]["business_name"], "Test Studio")
                self.assertEqual(seen["refused"], "The desk answered 401.")

    def test_catalog_selectors_document_ids_and_names(self):
        self.start_http()
        _, _, data = self.request("tools/list")
        tools = {entry["name"]: entry for entry in data["result"]["tools"]}
        for tool in ("availability", "quote"):
            for field in ("service", "staff"):
                with self.subTest(tool=tool, field=field):
                    schema = tools[tool]["inputSchema"]["properties"][field]
                    for phrase in ("ID", "exact name", "case-insensitive"):
                        self.assertIn(phrase, schema.get("description", ""))

    def test_mixed_case_catalog_names_book_the_native_service_and_staff(self):
        self.service["staff_names"] = {"P1": "Alex Reyes"}
        self.start_http()
        self.initialize()
        for day, name in ((self.day, "cOnSuLtAtIoN"), ("2030-03-13", "fIrSt ViSiT")):
            with self.subTest(name=name):
                selectors = {"service": name, "staff": "aLeX rEyEs"}
                start = f"{day}T10:15:00+00:00"
                available = self.tool("availability", {**selectors, "day_from": day, "day_to": day})
                self.assertIn({**self.slot, "start": start, "staff_name": "Alex Reyes"}, available.get("slots", []))
                quote = self.tool("quote", {**selectors, "start": start})
                self.assertIn("approval_id", quote)
                booked = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
                native = self.system.get(booked["reference"])
                self.assertEqual((native["service"], native["staff"], native["start"]), ("S1", "P1", start))

    def test_full_book_over_http(self):
        self.start_http()
        self.initialize()

        booked = self.book_http()

        own_booking, = self.system.customer_bookings("C1")
        self.assertEqual(own_booking["reference"], booked["reference"])
        reference = own_booking["reference"]
        self.assertEqual(booked.get("booking_id"), reference)
        self.assertEqual(self.tool("my_bookings")["bookings"], [
            {**own_booking, "booking_id": reference},
        ])
        status = self.tool("status", {"reference": booked["reference"]})
        self.assertEqual(status["status"], "booked")
        self.assertEqual(status.get("reference"), booked["reference"])
        self.assertEqual(status.get("booking_id"), reference)
        self.assertIn(f"booking ID {reference}", status.get("message", ""))

    def test_status_returns_the_desks_cancellation_receipt_only_to_the_owner(self):
        self.start_http()
        reference = self.book_http()["reference"]
        args = {"reference": reference}
        quote = self.tool("quote", {"kind": "cancel", **args})
        self.assertEqual(self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})["status"],
                         "cancelled")
        self.assertIsNone(self.system.get(reference))
        self.start_http()

        status = self.tool("status", args)
        self.assertEqual(status["status"], "cancelled")
        self.assertEqual(status["reference"], reference)
        self.assertEqual(status.get("booking_id"), reference)
        self.assertIn(f"booking ID {reference}", status["message"])
        self.assertEqual(status["cancelled_at"], self.now)  # the desk's clock stamps events

        self.identity["email"] = self.c2["email"]
        self.identity_file.write_text(json.dumps({self.identity_value: self.identity}), encoding="utf-8")
        self.assertEqual(self.tool("status", args), self.tool("status", {"reference": "missing"}))

    def test_status_does_not_claim_an_external_cancellation(self):
        self.start_http()
        reference = self.book_http()["reference"]
        self.system.cancel(reference)
        status = self.tool("status", {"reference": reference})
        self.assertEqual(status["status"], "refused")
        self.assertNotIn("cancelled_at", status)

    def test_confirm_accepts_only_yes_or_no_without_consuming_invalid_answers(self):
        self.start_http()
        _, _, listed = self.request("tools/list")
        confirm = next(tool for tool in listed["result"]["tools"] if tool["name"] == "confirm")
        self.assertEqual(confirm["inputSchema"]["properties"]["answer"]["enum"], ["yes", "no"])
        quote = self.tool("quote", {"service": "S1", "start": self.start})
        args = {"approval_id": quote["approval_id"], "answer": "Yes."}
        _, _, rejected = self.request("tools/call", {"name": "confirm", "arguments": args})
        self.assertEqual(rejected["error"]["code"], -32602)
        self.assertEqual(self.tool("confirm", {**args, "answer": "yes"})["status"], "booked")

    def test_contact_mapping_survives_restart_and_resolves_an_identity_mismatch(self):
        self.start_http()
        with patch.object(self.system, "find_customer", wraps=self.system.find_customer) as find:
            self.tool("my_bookings")
            self.assertEqual(find.call_count, 1)
            self.start_http()
            self.tool("my_bookings")
            self.assertEqual(find.call_count, 1)
            self.identity["email"] = self.c2["email"]
            self.identity_file.write_text(json.dumps({self.identity_value: self.identity}), encoding="utf-8")
            self.system.add_booking(self.slot, self.c2["id"])
            self.assertEqual(len(self.tool("my_bookings")["bookings"]), 1)
            self.assertEqual(find.call_count, 2)

    def test_cli_prints_actionable_local_adapter_settings_error(self):
        config, env = self.config(adapter={"module": "invalid_settings:Adapter", "settings": {}})
        (self.directory / "invalid_settings.py").write_text(
            "class Adapter:\n"
            "    def __init__(self, settings):\n"
            "        raise ValueError('Set the booking system URL environment variable')\n",
            encoding="utf-8",
        )
        result = subprocess.run(
            [sys.executable, "-B", "-m", "actdesk", "--settings", str(config)],
            capture_output=True, text=True, timeout=2, env={**os.environ, **env},
        )
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertEqual(result.stderr.strip(), "Set the booking system URL environment variable")

    def test_retry_same_request_id_over_http(self):
        self.start_http()
        self.initialize()
        first = self.book_http(request_id="repeat")
        self.service["price_cents"] = 9000
        other = self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00"})

        retry = self.tool("confirm", {"approval_id": other["approval_id"], "answer": "yes"}, request_id="repeat")

        self.assertEqual(retry, {
            **first, "message": first["message"] + " This request was already used for your earlier booking."
            " The new quote was not booked.",
        })
        saved, = self.system.customer_bookings("C1")
        self.assertEqual(retry.get("booking_id"), saved["reference"])
        self.assertEqual(retry["reference"], saved["reference"])
        self.assertIn(f'booking ID {saved["reference"]}', retry.get("message", ""))
        self.assertIn("$80.00", retry["message"])
        self.assertEqual(len(self.system.customer_bookings("C1")), 1)

    def test_an_ambiguous_customer_match_is_refused_not_bound(self):
        self.start_http()
        self.initialize()
        self.system.fail_next("find_customer", "ambiguous_customer")
        refused = self.tool("quote", {"service": "S1", "start": self.start})
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "customer_not_found"))
        self.assertIn("contact the business", refused["message"])
        self.assertNotIn("approval_id", refused)

    def test_pending_readback_keeps_the_native_reference(self):
        self.start_http()
        self.initialize()
        quote = self.tool("quote", {"service": "S1", "start": self.start})
        arguments = {"approval_id": quote["approval_id"], "answer": "yes"}
        self.system.fail_next("get", "unavailable")

        pending = self.tool("confirm", arguments)
        self.assertEqual(pending["status"], "pending")
        self.assertIn("reference", pending)
        self.assertIsNone(pending["reference"])
        saved, = self.system.customer_bookings("C1")
        with Journal(self.state_dir).transaction() as db:
            row = db.execute("SELECT state, result_json FROM writes").fetchone()
        self.assertEqual(row["state"], "pending")
        self.assertIsNotNone(row["result_json"])
        self.assertEqual(json.loads(row["result_json"])["references"], [saved["reference"]])
        recovered = self.tool("confirm", arguments)
        self.assertEqual(recovered["reference"], saved["reference"])
        self.assertEqual(recovered.get("booking_id"), saved["reference"])
        self.assertIn(f'booking ID {saved["reference"]}', recovered.get("message", ""))
        self.assertEqual(self.system.customer_bookings("C1"), [saved])

    def test_idle_180s_then_books(self):
        self.start_http()
        self.initialize()
        self.tool("offerings")
        self.now += 180

        booked = self.book_http()

        self.assertEqual(self.system.customer_bookings("C1")[0]["reference"], booked["reference"])

    def test_notice_sent_after_booking(self):
        sink = self.enterContext(socketserver.TCPServer(("127.0.0.1", 0), MailSink))
        sink.messages = Queue()
        thread = Thread(target=sink.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def stop():
            sink.shutdown()
            thread.join(timeout=2)

        self.addCleanup(stop)
        self.settings = replace(
            self.settings, smtp={"from": "desk@example.test"}, smtp_host="127.0.0.1",
            smtp_port=sink.server_address[1],
        )
        self.start_http()
        self.initialize()
        quote = self.tool("quote", {"service": "S1", "start": self.start})
        arguments = {"approval_id": quote["approval_id"], "answer": "yes"}
        self.assertTrue(sink.messages.empty())
        first = self.tool("confirm", arguments)

        mail = sink.messages.get(timeout=2)
        self.assertIn(b"To: c1@example.test", mail)
        self.assertIn(b"Booked First visit", mail)
        self.assertEqual(self.tool("confirm", arguments), first)
        self.assertTrue(sink.messages.empty())
        newer = f"{self.day}T11:15:00+00:00"
        for action, verb in (("change", b"Changed"), ("cancel", b"Cancelled")):
            quote = self.tool("quote", {"kind": action, "reference": first["reference"], "start": newer})
            self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
            self.assertIn(verb, sink.messages.get(timeout=2))

    def test_smtp_server_down_does_not_fail_booking(self):
        with socketserver.TCPServer(("127.0.0.1", 0), MailSink, bind_and_activate=False) as sink:
            sink.server_bind()  # Bound but never listening, so the connection is refused.
            self.settings = replace(
                self.settings, smtp={"from": "desk@example.test"}, smtp_host="127.0.0.1",
                smtp_port=sink.server_address[1],
            )
            self.start_http()
            with self.assertLogs("actdesk.notify", level="WARNING") as log:
                self.book_http()
            self.assertEqual(log.output[-1].split(":")[-1], "Could not send the booking notice.")

    def test_misconfigured_smtp_does_not_fail_booking(self):
        self.settings = replace(self.settings, smtp={})
        self.start_http()
        with self.assertLogs("actdesk.notify", level="WARNING"):
            self.book_http()

    def test_reads_do_not_create_customers(self):
        self.identity["email"] = "new@example.test"
        self.identity_file.write_text(json.dumps({self.identity_value: self.identity}), encoding="utf-8")
        path, env = self.config(customers="create")
        self.settings = load_settings(str(path), env)
        self.start_http()
        self.assertIn("services", self.tool("offerings"))
        self.assertIn("slots", self.tool("availability", {"service": "S1", "day_from": self.day, "day_to": self.day}))
        self.assertEqual(self.tool("my_bookings"), {"bookings": []})
        self.assertEqual(self.tool("status", {"reference": "missing"})["reason"], "not_yours")
        self.assertEqual(self.tool("confirm", {"approval_id": "unmapped", "answer": "no"})["status"], "refused")
        self.assertIsNone(self.system.find_customer(self.identity))
        self.book_http()
        self.assertIsNotNone(self.system.find_customer(self.identity))

    def test_existing_only_refuses_unmapped_quote_and_decline(self):
        self.identity["email"] = "new@example.test"
        self.identity_file.write_text(json.dumps({self.identity_value: self.identity}), encoding="utf-8")
        self.start_http()
        for name, args in (
            ("confirm", {"approval_id": "unmapped", "answer": "no"}),
            ("quote", {"service": "S1", "start": self.start}),
        ):
            with self.subTest(name=name):
                result = self.tool(name, args)
                self.assertEqual(result.get("status"), "refused")
                self.assertIn("existing customer", result.get("message", ""))
        self.assertIsNone(self.system.find_customer(self.identity))

    def test_invalid_input_and_handler_errors_have_different_codes(self):
        self.start_http()
        _, _, invalid = self.request("tools/call", {"name": "quote", "arguments": {"start": "not a date"}})
        self.assertEqual(invalid["error"]["code"], -32602)
        with patch.object(self.system, "services", side_effect=ValueError("private diagnostic")):
            _, _, internal = self.request("tools/call", {"name": "offerings"})
        self.assertEqual(internal["error"], {"code": -32603, "message": "Internal error"})

    def test_cli_prints_settings_error(self):
        config, _ = self.config(approval_routes=[])
        result = subprocess.run(
            [sys.executable, "-B", "-m", "actdesk", "--settings", str(config)],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.strip(), "Enable at least one approval route")

    def test_cli_fails_before_listening_if_adapter_construction_fails(self):
        config, env = self.config(adapter={"module": "broken_adapter:BrokenAdapter", "settings": {}})
        (self.directory / "broken_adapter.py").write_text(
            "class BrokenAdapter:\n"
            "    def __init__(self, settings):\n"
            "        raise RuntimeError('construction detail')\n", encoding="utf-8",
        )
        result = subprocess.run(
            [sys.executable, "-B", "-m", "actdesk", "--settings", str(config)],
            capture_output=True, text=True, timeout=2, env={**os.environ, **env},
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "Could not construct the desk adapter. Check its settings.")

    def test_extension_tool_listed_and_terms_extra_fingerprinted(self):
        (self.directory / "example_extension.py").write_text(
            "def terms_hook(terms):\n"
            "    terms['total_cents'] = 1\n"
            "    return {'room': 'A'}\n"
            "def register(desk):\n"
            "    assert set(vars(desk)) == {'offerings', 'availability', 'my_bookings', 'status', 'quote'}\n"
            "    assert not hasattr(desk, 'adapter')\n"
            "    def room(customer):\n"
            "        return {'room': 'A', 'bookings': desk.my_bookings(customer)['bookings']}\n"
            "    spec = {'description': 'Show the room', 'inputSchema': {'type': 'object'}, 'handler': room}\n"
            "    return [{**spec, 'name': 'room'}, {**spec, 'name': 'annotated_room', "
            "'annotations': {'readOnlyHint': True, 'openWorldHint': True}}]\n",
            encoding="utf-8",
        )
        config, env = self.config(extensions="example_extension")
        self.settings = load_settings(str(config), env)
        system = self.system
        constructions = []

        class CountingAdapter:
            def __init__(self):
                constructions.append(self)
                self.booking_reads = 0

            def __getattr__(self, name):
                return getattr(system, name)

            def customer_bookings(self, customer):
                self.booking_reads += 1
                return system.customer_bookings(customer)

        self.start_http(CountingAdapter)
        self.assertEqual(len(constructions), 1)
        self.initialize()

        _, _, data = self.request("tools/list")
        tools = {tool["name"]: tool for tool in data["result"]["tools"]}
        self.assertNotIn("handler", tools["room"])
        self.assertNotIn("annotations", tools["room"])
        self.assertEqual(tools["annotated_room"]["annotations"], {"readOnlyHint": True, "openWorldHint": True})
        for _ in range(4):
            self.assertEqual(self.tool("room"), {"room": "A", "bookings": []})
            self.tool("my_bookings")
        self.assertEqual(len(constructions), 1)
        self.assertEqual(constructions[0].booking_reads, 8)
        quote = self.tool("quote", {"service": "S1", "start": self.start})
        self.assertEqual(quote["terms"]["extra"], {"room": "A"})
        self.assertEqual(quote["terms"]["total_cents"], 8000)
        self.assertEqual(quote["fingerprint"], fingerprint(quote["terms"]))
        self.assertNotEqual(quote["fingerprint"], fingerprint({**quote["terms"], "extra": {"room": "B"}}))

    def test_state_only_in_state_dir(self):
        toolkit = self.directory / "toolkit"
        shutil.copytree(
            Path(__file__).resolve().parents[1], toolkit / "actdesk",
            ignore=shutil.ignore_patterns("tests", "__pycache__"),
        )
        paths = list(toolkit.rglob("*")) + [toolkit]
        for path in paths:
            path.chmod(0o555 if path.is_dir() else 0o444)

        def restore():
            for path in reversed(paths):
                path.chmod(0o755 if path.is_dir() else 0o644)

        self.addCleanup(restore)
        before = {path.relative_to(toolkit) for path in toolkit.rglob("*")}
        self.start_cli(toolkit, read_only=True)
        self.initialize()
        local = datetime.now(ZoneInfo("Europe/Lisbon")) + timedelta(days=2)
        start = local.replace(hour=10, minute=15, second=0, microsecond=0).isoformat()
        self.book_http(start)

        self.assertEqual(set(path.relative_to(toolkit) for path in toolkit.rglob("*")), before)
        self.assertTrue((self.state_dir / "desk.sqlite3").is_file())
