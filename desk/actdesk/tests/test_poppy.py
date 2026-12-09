"""Acceptance checks for contract C2: Poppy file, operations fields, provenance, quote expiry, funnel."""

import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from actdesk.journal import Journal
from actdesk.settings import load_settings
from actdesk.tests.test_desk_book import DeskFixture
from actdesk.tests import test_server


ROOT = Path(__file__).resolve().parents[2]


class PoppyFileTests(test_server.ServerTests):
    def get(self, path, headers=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request("GET", path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.getheader("Content-Type"), response.read()
        finally:
            connection.close()

    def test_signed_out_poppy_file_names_the_business_and_its_mcp_endpoint(self):
        self.start_http()
        code, content_type, body = self.get("/.well-known/poppy.json")
        self.assertEqual(code, 200)
        self.assertEqual(content_type, "application/json")
        document = json.loads(body)
        origin = f"127.0.0.1:{self.port}"
        self.assertEqual(document["protocol_version"], "1.0")
        self.assertEqual(document["organization"], {"name": "Test Studio", "domain": origin})
        api, = document["apis"]
        self.assertEqual((api["type"], api["url"]), ("mcp", f"http://{origin}/mcp"))
        self.assertIn("Test Studio", api["description"])
        self.assertNotIn("ACT", body.decode())

    def test_poppy_file_uses_the_public_url_from_settings(self):
        for url, domain in (("https://book.example.test", "book.example.test"),
                            ("https://book.example.test:8443/", "book.example.test:8443")):
            with self.subTest(url=url):
                self.settings = replace(self.settings, public_url=url)
                self.start_http()
                document = json.loads(self.get("/.well-known/poppy.json")[2])
                self.assertEqual(document["organization"]["domain"], domain)
                self.assertEqual(document["apis"][0]["url"], f"https://{domain}/mcp")

    def test_poppy_file_drops_the_default_https_port(self):
        self.settings = replace(self.settings, public_url="https://book.example.test:443")
        self.start_http()
        document = json.loads(self.get("/.well-known/poppy.json")[2])
        self.assertEqual(document["organization"]["domain"], "book.example.test")
        self.assertEqual(document["apis"][0]["url"], "https://book.example.test/mcp")

    def test_no_poppy_file_when_listening_on_all_interfaces_without_public_url(self):
        from actdesk.server import _DeskHTTP
        for host in ("0.0.0.0", "::"):
            with self.subTest(host=host):
                server = SimpleNamespace(settings=replace(self.settings, listen={"host": host}), server_port=8080)
                self.assertIsNone(_DeskHTTP.poppy(server))
                server.settings = replace(server.settings, public_url="https://book.example.test")
                self.assertEqual(_DeskHTTP.poppy(server)["apis"][0]["url"], "https://book.example.test/mcp")
        self.settings = replace(self.settings, listen={"host": "127.0.0.1"})
        self.start_http()
        with patch("actdesk.server._DeskHTTP.poppy", return_value=None):
            self.assertEqual(self.get("/.well-known/poppy.json")[0], 404)

    def test_public_url_must_be_https_except_on_loopback(self):
        _, env = self.config()
        for url in ("https://book.example.test", "http://127.0.0.1:8080", "http://localhost:8080", "http://[::1]:8080"):
            with self.subTest(url=url):
                self.assertEqual(load_settings(str(self.config(public_url=url)[0]), env).public_url, url)
        for url in ("http://book.example.test", "http://10.0.0.5:8080", "http://localhost.example.test", "ftp://x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                load_settings(str(self.config(public_url=url)[0]), env)

    def test_desk_json_accepts_public_url_and_quote_expiry(self):
        config, env = self.config(public_url="https://book.example.test", quote_expiry_minutes=20)
        settings = load_settings(str(config), env)
        self.assertEqual((settings.public_url, settings.quote_expiry_minutes), ("https://book.example.test", 20))
        defaults = load_settings(str(self.config()[0]), env)
        self.assertEqual((defaults.public_url, defaults.quote_expiry_minutes), (None, 10))
        for bad in ({"quote_expiry_minutes": 0}, {"quote_expiry_minutes": "10"}, {"public_url": "book.example.test"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                load_settings(str(self.config(**bad)[0]), env)

    def test_other_paths_still_need_the_bearer(self):
        self.start_http()
        self.assertEqual(self.get("/mcp")[0], 401)
        self.assertEqual(self.get("/.well-known/other.json")[0], 404)

    def test_caller_kind_is_token_today(self):
        from actdesk.server import caller_kind
        self.assertEqual(caller_kind({"Authorization": "Bearer x"}), "token")

    def test_confirm_accepts_approved_by_and_journals_it(self):
        self.start_http()
        _, _, data = self.request("tools/list")
        confirm, = [entry for entry in data["result"]["tools"] if entry["name"] == "confirm"]
        self.assertEqual(confirm["inputSchema"]["properties"]["approved_by"]["enum"], ["person", "agent", "user"])
        self.assertNotIn("approved_by", confirm["inputSchema"]["required"])
        for index, approved_by in enumerate(("person", "agent", None)):
            with self.subTest(approved_by=approved_by):
                quote = self.tool("quote", {"service": "S1", "start": f"2030-03-1{2 + index}T10:15:00+00:00"})
                args = {"approval_id": quote["approval_id"], "answer": "yes"}
                if approved_by:
                    args["approved_by"] = approved_by
                self.assertEqual(self.tool("confirm", args)["status"], "booked")
                detail = self.event_detail("approved", quote["approval_id"])
                self.assertEqual(detail["approved_by"], approved_by or "unknown")
                self.assertEqual(detail["caller"], "token")
        quote = self.tool("quote", {"service": "S1", "start": "2030-03-15T10:15:00+00:00"})
        code, _, data = self.request("tools/call", {"name": "confirm", "arguments": {
            "approval_id": quote["approval_id"], "answer": "yes", "approved_by": "robot"}})
        self.assertEqual(data["error"]["code"], -32602)
        self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "no", "approved_by": "person"})
        self.assertEqual(self.event_detail("declined", quote["approval_id"])["approved_by"], "person")

    def test_approved_by_accepts_user_as_an_alias_of_person(self):
        self.start_http()
        _, _, data = self.request("tools/list")
        confirm, = [entry for entry in data["result"]["tools"] if entry["name"] == "confirm"]
        self.assertIn("user", confirm["inputSchema"]["properties"]["approved_by"]["enum"])
        quote = self.tool("quote", {"service": "S1", "start": "2030-03-16T10:15:00+00:00"})
        self.assertEqual(self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes",
                                               "approved_by": "user"})["status"], "booked")
        self.assertEqual(self.event_detail("approved", quote["approval_id"])["approved_by"], "person")

    def event_detail(self, kind, approval_id):
        with Journal(self.state_dir).transaction() as db:
            rows = db.execute("SELECT detail_json FROM events WHERE kind = ?", (kind,)).fetchall()
        details = [json.loads(row[0]) for row in rows]
        return next(detail for detail in details if detail.get("approval_id") == approval_id)


class OperationTests(DeskFixture):
    def test_quote_carries_a_poppy_operation_and_keeps_existing_fields(self):
        quote = self.quote(self.c1)
        self.assertTrue({"terms", "fingerprint", "approval_id", "ask"} <= quote.keys())
        operation = quote["operation"]
        self.assertEqual(operation["operation_id"], quote["approval_id"])
        self.assertEqual(operation["revision"], quote["fingerprint"])
        self.assertEqual(operation["summary"], quote["ask"])
        self.assertEqual(operation["terms"], quote["terms"])
        expires = datetime.fromisoformat(operation["expires_at"])
        self.assertIsNotNone(expires.utcoffset())
        self.assertEqual(expires.timestamp(), self.now + 600)
        self.assertIs(quote["at_most_once"], True)

    def test_confirm_results_carry_the_operation(self):
        quote = self.quote(self.c1)
        booked = self.confirm(self.c1, quote)
        self.assertEqual(booked["status"], "booked")
        self.assertEqual(booked["operation"], quote["operation"])
        self.assertIs(booked["at_most_once"], True)
        replay = self.confirm(self.c1, quote)
        self.assertEqual(replay["operation"]["operation_id"], quote["approval_id"])
        other = self.desk.confirm(self.c2, quote["approval_id"], "yes")
        self.assertNotIn("operation", other)

    def test_quote_expires_after_10_minutes_by_default_with_a_fresh_quote(self):
        quote = self.quote(self.c1)
        self.assertIn("expires after 10 minutes", quote["ask"])
        self.assertEqual(quote["terms"]["approval_minutes"], 10)
        self.now += 601
        result = self.confirm(self.c1, quote, request_key="late")
        self.assertEqual((result["status"], result["reason"]), ("refused", "quote_expired"))
        fresh = result["quote"]
        self.assertNotEqual(fresh["approval_id"], quote["approval_id"])
        self.assertEqual(datetime.fromisoformat(fresh["operation"]["expires_at"]).timestamp(), self.now + 600)
        self.assertFalse(self.desk.my_bookings(self.c1)["bookings"])
        replay = self.replay_for_new_quote(self.c1, "late")
        self.assertEqual(replay["reason"], "quote_expired")
        self.assertIn("approval_id", replay["quote"])
        self.assertEqual(self.confirm(self.c1, fresh)["status"], "booked")

    def test_quote_is_accepted_at_its_exact_expires_at(self):
        quote = self.quote(self.c1)
        self.now = datetime.fromisoformat(quote["operation"]["expires_at"]).timestamp()
        self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")

    def test_quote_expiry_is_configurable(self):
        self.desk.settings = replace(self.settings, quote_expiry_minutes=20)
        quote = self.quote(self.c1)
        self.assertIn("expires after 20 minutes", quote["ask"])
        self.now += 15 * 60
        self.assertEqual(self.confirm(self.c1, quote)["status"], "booked")


class ReadmeTests(unittest.TestCase):
    def test_poppy_notes_live_in_their_own_file(self):
        readme = (ROOT / "actdesk" / "README.md").read_text(encoding="utf-8")
        self.assertFalse("## Poppy" in readme, "actdesk/README.md still has the Poppy section")
        self.assertEqual(readme.count("REFERENCE.md"), 1)  # integration folded POPPY.md into REFERENCE.md
        poppy = (ROOT / "actdesk" / "REFERENCE.md").read_text(encoding="utf-8")
        for text in ("/.well-known/poppy.json", "quote_expiry_minutes", "python3 -m actdesk.funnel", "operation_id"):
            self.assertIn(text, poppy)


class FunnelTests(DeskFixture):
    def run_funnel(self, *args):
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        return subprocess.run([sys.executable, "-B", "-m", "actdesk.funnel", *args], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=30)

    def test_funnel_counts_per_caller_kind_without_personal_data(self):
        self.assertEqual(self.confirm(self.c1, self.quote(self.c1))["status"], "booked")
        declined = self.quote(self.c2, start="2030-03-12T11:15:00+00:00")
        self.assertEqual(self.desk.confirm(self.c2, declined["approval_id"], "no")["status"], "declined")
        late = self.quote(self.c2, start="2030-03-12T12:00:00+00:00")
        self.now += 601
        self.assertEqual(self.confirm(self.c2, late)["reason"], "quote_expired")
        theirs = self.quote(self.c1, start="2030-03-12T11:15:00+00:00")
        self.assertEqual(self.confirm(self.c2, theirs)["reason"], "approval_unknown")
        self.desk.caller = "poppy"
        poppy = self.quote(self.c3, start="2030-03-13T10:15:00+00:00")
        self.assertEqual(self.confirm(self.c3, poppy)["status"], "booked")

        result = self.run_funnel("--state-dir", self.settings.state_dir)

        self.assertEqual(result.returncode, 0, result.stderr)
        counts = json.loads(result.stdout)
        self.assertEqual(set(counts), {"front_door", "poppy", "token"})
        self.assertEqual(counts["poppy"], {"quoted": 1, "approved": 1, "booked": 1, "refused": 0, "expired": 0, "orphaned": 0})
        self.assertEqual(counts["front_door"], {"quoted": 0, "approved": 0, "booked": 0, "refused": 0, "expired": 0, "orphaned": 0})
        token = counts["token"]
        self.assertEqual((token["approved"], token["booked"], token["expired"]), (1, 1, 1))
        self.assertGreaterEqual(token["refused"], 1)
        self.assertGreaterEqual(token["quoted"], 5)
        for private in ("example.test", "Customer", self.c1["id"], self.c2["id"], self.c3["id"]):
            self.assertNotIn(private, result.stdout)

    def test_funnel_reads_the_state_dir_from_desk_settings(self):
        self.confirm(self.c1, self.quote(self.c1))
        folder = Path(self.settings.state_dir)
        (folder / "desk.json").write_text(json.dumps(json.loads(
            (ROOT / "actdesk" / "templates" / "desk.json").read_text(encoding="utf-8")) | {"state_dir": "."}))
        env = {**os.environ, "PYTHONPATH": str(ROOT), "ACTDESK_CUSTOMERS": "customers.json", "ACTDESK_PORT": "0"}
        result = subprocess.run([sys.executable, "-B", "-m", "actdesk.funnel", "--settings", str(folder / "desk.json")],
                                cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["token"]["booked"], 1)


def load_tests(loader, standard, pattern):
    # Run only this file's checks, not the server tests PoppyFileTests inherits its fixture from.
    return unittest.TestSuite(case(name) for case in (PoppyFileTests, OperationTests, ReadmeTests, FunnelTests)
                              for name in vars(case) if name.startswith("test_"))
