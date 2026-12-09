"""Desk 0.6 integration: its parts working together on one desk."""

import json
import re
import sqlite3
import unittest
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path

from actdesk.adapter import AdapterError
from actdesk.funnel import funnel
from actdesk.server import caller_kind
from actdesk.tests.test_guest import GuestFixture, assertion, session


class MergedContractTests(GuestFixture):
    http, webmcp_tools = GuestFixture._base.http, GuestFixture._base.webmcp_tools

    def book_as(self, start, **contact):
        quote = self.tool("quote", {"service": "S1", "start": start, **contact})
        return quote, self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes",
                                            "approved_by": "person"})

    def test_funnel_counts_each_caller_kind_the_guest_resolver_names(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_token()
        self.book_as(self.start)
        self.as_poppy(session("funnel-poppy"))
        self.book_as(f"{self.day}T11:15:00+00:00", name="Pat", email="pat@example.test")
        self.as_front_door("funnel-subject")
        self.book_as("2030-03-13T10:15:00+00:00", name="Dora", email="dora@example.test")

        counts = funnel(self.state_dir)

        for kind in ("token", "poppy", "front_door"):
            self.assertEqual((counts[kind]["quoted"], counts[kind]["approved"], counts[kind]["booked"]), (1, 1, 1),
                             kind)

    def test_guest_quotes_carry_the_poppy_operation_fields(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_poppy(session("operation-guest"))
        quote, booked = self.book_as(self.start, name="Olive", email="olive@example.test")

        self.assertIs(quote["at_most_once"], True)
        self.assertEqual(quote["operation"]["operation_id"], quote["approval_id"])
        self.assertEqual(booked["status"], "booked")
        self.assertEqual(booked["operation"]["operation_id"], quote["approval_id"])

    def test_webmcp_marks_confirm_and_claim_finish_consequential_on_a_guest_desk(self):
        self.settings = replace(self.settings, allowed_origins=("https://shop.example",))
        self.start_http()

        _, tools = self.webmcp_tools()

        self.assertTrue({"claim_start", "claim_finish"} <= {tool["name"] for tool in tools})
        self.assertEqual({tool["name"] for tool in tools if tool["annotations"]["consequentialHint"]},
                         {"confirm", "claim_finish"})

    def test_an_ambiguous_contact_answers_like_any_other_on_a_guest_desk(self):
        shared, email = "+15550199", "family@example.test"
        find = self.system.find_customer

        def ambiguous(contact):
            if shared in (contact.get("phone") or "") or contact.get("email") == email:
                raise AdapterError("ambiguous_customer")
            return find(contact)

        self.system.find_customer = ambiguous
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_poppy(session("ambiguous-guest"))

        self.assertEqual(self.tool("claim_start", {"phone": shared}), self.tool("claim_start", {"phone": "+15550177"}))
        self.assertEqual([row for row in self.outbox() if row["phone"] == shared], [])
        quote = self.tool("quote", {"service": "S1", "start": self.start, "name": "Fam", "email": email})
        self.assertIn("approval_id", quote)  # G6: quote no longer looks the contact up


SHOP, OTHER = "https://shop.example", "https://other.example"


class CookieTests(GuestFixture):
    """The fourth C1 source: a per-visitor cookie the desk issues to pages on listed origins."""

    http, webmcp_tools, preflight = (GuestFixture._base.http, GuestFixture._base.webmcp_tools,
                                     GuestFixture._base.preflight)

    def setUp(self):
        super().setUp()
        self.settings = replace(self.settings, customers="create", allowed_origins=(SHOP, OTHER))

    def page(self, name, arguments=None, *, origin=SHOP, cookie=None, **headers):
        """Call a tool as a page would; return (HTTP status, Set-Cookie header or None, structured result)."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments or {}}})
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers}
        if origin:
            headers["Origin"] = origin
        if cookie:
            headers["Cookie"] = cookie
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request("POST", "/mcp", body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            result = json.loads(data).get("result", {}).get("structuredContent") if data else None
            return response.status, response.getheader("Set-Cookie"), result
        finally:
            connection.close()

    def visitor(self, origin=SHOP):
        status, set_cookie, _ = self.page("offerings", origin=origin)
        self.assertEqual(status, 200)
        self.assertIsNotNone(set_cookie)
        return set_cookie.split(";")[0]

    def book(self, cookie, email, start=None, origin=SHOP):
        _, _, quote = self.page("quote", {"service": "S1", "start": start or self.start, "name": "Page Guest",
                                          "email": email}, origin=origin, cookie=cookie)
        _, _, booked = self.page("confirm", {"approval_id": quote["approval_id"], "answer": "yes"},
                                 origin=origin, cookie=cookie)
        self.assertEqual(booked["status"], "booked", booked)
        return booked["reference"]

    def seen(self, cookie, origin=SHOP):
        status, set_cookie, result = self.page("my_bookings", origin=origin, cookie=cookie)
        self.assertEqual(status, 200)
        return set_cookie, result

    def test_first_call_from_a_listed_origin_gets_an_httponly_cookie_bound_to_mcp(self):
        self.start_http()
        status, set_cookie, result = self.page("offerings")
        self.assertEqual(status, 200)
        self.assertIn("services", result)
        attributes = [part.strip() for part in set_cookie.split(";")]
        self.assertRegex(attributes[0], r"^act_guest=[A-Za-z0-9_.-]{40,}$")
        self.assertIn("HttpOnly", attributes)
        self.assertIn("Path=/mcp", attributes)
        cookie = attributes[0]
        self.assertIsNone(self.page("offerings", cookie=cookie)[1], "a valid cookie is not reissued")
        _, _, quote = self.page("quote", {"service": "S1", "start": self.start, "name": "Page Guest",
                                          "email": "page@example.test"}, cookie=cookie)
        self.assertIn("approval_id", quote)

    def test_cookie_is_secure_and_cross_site_except_on_a_loopback_desk(self):
        self.start_http()
        attributes = self.visitor().split(";")
        self.assertNotIn("Secure", self.page("offerings")[1])
        # Behind an https proxy the shipped text stub refuses to start, so this desk sends real texts.
        (self.directory / "proxied.py").write_text("def register(desk):\n    return []\n"
                                                   "def send_sms(phone, text):\n    pass\n", encoding="utf-8")
        self.settings = replace(self.settings, public_url="https://book.example.test", extensions="proxied",
                                config_dir=str(self.directory))
        self.start_http()
        attributes = [part.strip() for part in self.page("offerings")[1].split(";")]
        for attribute in ("Secure", "HttpOnly", "SameSite=None", "Partitioned", "Path=/mcp"):
            self.assertIn(attribute, attributes)

    def test_cookie_is_never_issued_to_an_unlisted_origin_or_without_an_origin(self):
        self.start_http()
        for origin in ("https://evil.example", "https://shop.example.evil.example", "null"):
            with self.subTest(origin=origin):
                status, set_cookie, _ = self.page("offerings", origin=origin)
                self.assertEqual((status, set_cookie), (403, None))
        self.assertEqual(self.page("offerings", origin=None)[:2], (200, None))
        self.assertEqual(self.page("offerings", origin=f"http://127.0.0.1:{self.port}")[:2], (200, None))

    def test_cookie_is_never_issued_by_a_bearer_file_desk(self):
        self.settings = replace(self.settings, identity={"kind": "bearer_file"})
        self.start_http()
        status, set_cookie, _ = self.page("offerings", Authorization="Bearer " + self.identity_value)
        self.assertEqual((status, set_cookie), (200, None))

    def test_cookie_from_origin_a_is_refused_from_origin_b(self):
        self.start_http()
        cookie = self.visitor(SHOP)
        reference = self.book(cookie, "shop@example.test")

        set_cookie, result = self.seen(cookie, origin=OTHER)

        self.assertEqual(result["reason"], "customer_ref_required")
        self.assertIsNone(set_cookie, "a cookie bound to another origin is refused, not replaced")
        self.assertEqual(self.page("quote", {"service": "S1", "start": self.start, "name": "X",
                                             "email": "x@example.test"}, origin=OTHER, cookie=cookie)[2]["reason"],
                         "customer_ref_required")
        self.assertEqual([booking["reference"] for booking in self.seen(cookie)[1]["bookings"]], [reference])

    def test_a_cookie_cannot_see_another_visitors_bookings(self):
        self.start_http()
        first, second = self.visitor(), self.visitor()
        self.assertNotEqual(first, second)
        mine = self.book(first, "first@example.test")
        theirs = self.book(second, "second@example.test", start=f"{self.day}T11:15:00+00:00")

        self.assertEqual([booking["reference"] for booking in self.seen(first)[1]["bookings"]], [mine])
        self.assertEqual([booking["reference"] for booking in self.seen(second)[1]["bookings"]], [theirs])
        status = self.page("status", {"reference": theirs}, cookie=first)[2]
        self.assertNotEqual(status.get("status"), "booked")
        name, _, value = first.partition("=")
        token, _, mac = value.partition(".")
        forged = f"{name}={token[:-1]}{'A' if token[-1] != 'A' else 'B'}.{mac}"
        self.assertEqual(self.seen(forged)[1]["reason"], "customer_ref_required")

    def test_returning_customer_links_through_claim(self):
        self.start_http()
        cookie = self.visitor()
        _, _, started = self.page("claim_start", {"phone": "+15550100"}, cookie=cookie)
        self.assertEqual(started["status"], "code_sent")
        _, _, claimed = self.page("claim_finish", {"phone": "+15550100", "code": self.code_for("+15550100")},
                                  cookie=cookie)
        self.assertEqual(claimed["status"], "claimed")
        _, _, quote = self.page("quote", {"service": "S1", "start": self.start}, cookie=cookie)
        _, _, booked = self.page("confirm", {"approval_id": quote["approval_id"], "answer": "yes"}, cookie=cookie)
        self.assertEqual(self.system.get(booked["reference"])["customer"], self.phoebe["id"])
        self.assertEqual(self.seen(self.visitor())[1]["bookings"], [])

    def test_cookie_ranks_after_poppy_session_and_a_forged_visitor_header_is_ignored(self):
        self.start_http()
        cookie = self.visitor()
        mine = self.book(cookie, "cookie@example.test")
        status, set_cookie, result = self.page("my_bookings", cookie=cookie,
                                               **self.poppy(session("ranked-poppy")))
        self.assertEqual(result["bookings"], [])
        status, set_cookie, result = self.page("my_bookings", origin=None, **{"ACT-Visitor": cookie.split("=")[1]})
        self.assertEqual(result["reason"], "customer_ref_required")
        self.assertEqual(caller_kind({"ACT-Visitor": "x"}), "cookie")
        self.assertEqual(caller_kind({"ACT-Visitor": "x", "Poppy-Session": "p"}), "poppy")
        self.assertEqual([booking["reference"] for booking in self.seen(cookie)[1]["bookings"]], [mine])

    def test_a_signed_out_front_door_call_never_falls_back_to_a_cookie(self):
        self.start_http()
        cookie = self.visitor()
        self.book(cookie, "door@example.test")
        for presented in (cookie, None):
            with self.subTest(cookie=bool(presented)):
                door = {"ACT-Door-Assertion": assertion(self.secret, now=self.now)}
                _, set_cookie, result = self.page("my_bookings", cookie=presented, **door)
                self.assertEqual((set_cookie, result["reason"]), (None, "customer_ref_required"))

    def test_journal_keeps_only_a_keyed_hash_of_the_cookie(self):
        self.start_http()
        cookie = self.visitor()
        self.book(cookie, "hash@example.test")
        token = cookie.partition("=")[2].partition(".")[0]
        with sqlite3.connect(self.state_dir / "desk.sqlite3") as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            dump = "".join(str(row) for table in tables for row in db.execute(f"SELECT * FROM {table}"))
        self.assertNotIn(token, dump)
        self.assertIn("cookie:", dump)

    def test_page_script_sends_credentials_and_cors_allows_them_for_listed_origins_only(self):
        self.start_http()
        script, _ = self.webmcp_tools()
        self.assertIn('credentials: "include"', script)
        code, headers, _ = self.preflight(SHOP)
        self.assertEqual((code, headers.get("access-control-allow-credentials")), (204, "true"))
        code, headers, _ = self.preflight("https://evil.example")
        self.assertEqual(code, 403)
        self.assertNotIn("access-control-allow-credentials", headers)


DESK = Path(__file__).resolve().parents[1]


class ReadmeSplitTests(unittest.TestCase):
    def test_readme_fits_the_base_budget_and_names_the_reference_without_linking_it(self):
        readme = (DESK / "README.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(readme.encode()), 10_304)
        self.assertIn("REFERENCE.md", readme)
        for heading in ("## Guest identity", "## Tools on the business's own page", "## Poppy"):
            self.assertNotIn(heading, readme)

    def test_no_markdown_file_links_the_reference(self):
        for path in DESK.parent.rglob("*.md"):
            if ".git" not in path.parts:
                with self.subTest(path=str(path.relative_to(DESK.parent))):
                    self.assertIsNone(re.search(r"\]\([^)]*(REFERENCE|POPPY)\.md", path.read_text(encoding="utf-8")))

    def test_reference_holds_the_moved_material(self):
        reference = (DESK / "REFERENCE.md").read_text(encoding="utf-8")
        for text in ("Poppy-Session", "front_door_secret_env", "claim_start", "texts_per_hour", "act_guest",
                     "/webmcp.js", "allowed_origins", "/.well-known/poppy.json", "quote_expiry_minutes",
                     "python3 -m actdesk.funnel", "operation_id", "price_change", "--adapter-settings",
                     "Shopmonkey", "adapters/shopmonkey.md", "ambiguous_customer"):
            self.assertIn(text, reference)
        self.assertFalse((DESK / "POPPY.md").exists(), "POPPY.md is folded into REFERENCE.md")


def load_tests(loader, standard, pattern):
    # Run only this file's checks, not the guest tests its fixture comes from.
    return unittest.TestSuite(case(name) for case in (MergedContractTests, CookieTests, ReadmeSplitTests)
                              for name in vars(case) if name.startswith("test_"))
