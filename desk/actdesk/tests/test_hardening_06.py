"""Desk 0.6 hardening: journal privacy, the text stub, shared phones, dropped cookies and old rows."""

import re
import sqlite3
import unittest
from dataclasses import replace
from pathlib import Path
from socketserver import TCPServer
from types import SimpleNamespace
from unittest.mock import patch

from actdesk.adapter import AdapterError
from actdesk.funnel import funnel
from actdesk.server import _DeskHTTP, serve
from actdesk.tests.test_easy_appointments import response, stub
from actdesk.tests.test_guest import GuestFixture, PHONE, session
from actdesk.tests.test_integration_06 import CookieTests


DESK = Path(__file__).resolve().parents[1]


class JournalPrivacyTests(GuestFixture):
    def test_journal_db_holds_no_contact_details(self):
        """The outbox is the SMS test stub's, which is kept only for loopback desks."""
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_poppy(session("privacy"))
        quote = self.tool("quote", {"service": "S1", "start": self.start, "name": "Priya Private",
                                    "email": "priya@example.test", "phone": "+15557654321"})
        self.assertEqual(self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})["status"],
                         "booked")
        self.as_poppy(session("stranger"))
        self.tool("claim_start", {"phone": "+1 555 000 9999"})   # unknown number
        self.assertEqual(self.claim(PHONE)["status"], "claimed")  # known number: code text in outbox
        self.assertEqual(len(self.tool("my_bookings")["bookings"]), 0)
        with sqlite3.connect(self.state_dir / "desk.sqlite3") as db:
            found = {}
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'outbox'"):
                dump = " ".join(str(row) for row in db.execute(f"SELECT * FROM {table}"))
                for needle in ("Priya", "priya@example.test", "5557654321", "15550009999", "5550100",
                               "Phoebe", "p@example.test"):
                    if needle in dump:
                        found.setdefault(table, []).append(needle)
        self.assertEqual(found, {}, f"personal data in the journal: {found}")

    def test_limits_still_count_per_unknown_number(self):
        self.start_http()
        self.as_poppy(session("limits"))
        self.assertEqual(self.tool("claim_start", {"phone": "+1 555 000 9999"})["status"], "code_sent")
        self.assertEqual(self.tool("claim_start", {"phone": "15550009999"})["reason"], "claim_pending")
        self.assertEqual(self.tool("claim_start", {"phone": "+15550009998"})["status"], "code_sent")


class TextStubTests(GuestFixture):
    def test_the_outbox_stub_refuses_to_start_a_guest_desk_off_loopback(self):
        self.settings = replace(self.settings, listen={"host": "0.0.0.0"})
        with patch.object(TCPServer, "__init__", side_effect=RuntimeError("would bind")), \
                self.assertRaisesRegex(ValueError, "outbox"):
            serve(self.settings, self.system)

    def test_the_outbox_stub_refuses_to_start_a_guest_desk_behind_a_proxy(self):
        """Loopback behind an https proxy is still public."""
        settings = replace(self.settings, listen={"host": "127.0.0.1"}, public_url="https://desk.shop.example")
        with patch.object(TCPServer, "__init__", side_effect=RuntimeError("would bind")), \
                self.assertRaisesRegex(ValueError, "outbox"):
            serve(settings, self.system)

    def test_the_outbox_stub_still_starts_a_loopback_desk_with_a_loopback_public_url(self):
        for url in (None, "http://127.0.0.1:8080", "https://localhost"):
            with self.subTest(url=url), patch.object(TCPServer, "__init__", side_effect=RuntimeError("would bind")):
                with self.assertRaisesRegex(RuntimeError, "would bind"):
                    serve(replace(self.settings, listen={"host": "127.0.0.1"}, public_url=url), self.system)

    def test_a_real_text_provider_or_a_bearer_desk_may_listen_anywhere(self):
        (self.directory / "texting.py").write_text("def register(desk):\n    return []\n"
                                                   "def send_sms(phone, text):\n    pass\n", encoding="utf-8")
        for settings in (replace(self.settings, extensions="texting", config_dir=str(self.directory)),
                         replace(self.settings, identity={"kind": "bearer_file"})):
            with self.subTest(identity=settings.identity["kind"]), \
                    patch.object(TCPServer, "__init__", side_effect=RuntimeError("would bind")):
                with self.assertRaisesRegex(RuntimeError, "would bind"):
                    serve(replace(settings, listen={"host": "0.0.0.0"}), self.system)


class EasyAppointmentsSharedPhone(unittest.TestCase):
    def test_shared_phone_is_ambiguous_like_shopmonkey(self):
        """Two customers sharing one phone number are ambiguous in Easy!Appointments, as in Shopmonkey."""
        rows = [{"id": 7, "firstName": "Parent", "lastName": "", "email": "p@example.test", "phone": "555-0100"},
                {"id": 8, "firstName": "Teen", "lastName": "", "email": "t@example.test", "phone": "(555) 0100"}]
        with stub(lambda *_: response(rows)) as (adapter, _):
            with self.assertRaises(AdapterError) as raised:
                found = adapter.find_customer_by_phone("555 0100")
                self.fail(f"bound customer {found['id']} of two sharing the number")
            self.assertEqual(raised.exception.code, "ambiguous_customer")

    def test_one_matching_customer_still_binds(self):
        rows = [{"id": 7, "firstName": "Parent", "lastName": "", "email": "p@example.test", "phone": "555-0100"},
                {"id": 9, "firstName": "Other", "lastName": "", "email": "o@example.test", "phone": "555-0199"}]
        with stub(lambda *_: response(rows)) as (adapter, _):
            self.assertEqual(adapter.find_customer_by_phone("555 0100")["id"], "7")


class DroppedCookieTests(CookieTests):
    def test_a_browser_that_drops_the_cookie_is_refused_and_counts_its_customer_orphaned(self):
        """A browser that drops the cookie is refused instead of booked."""
        self.start_http()
        before = len(self.system._customers)
        _, c1, quote = self.page("quote", {"service": "S1", "start": self.start, "name": "Safari Guest",
                                           "email": "safari@example.test"})
        _, c2, confirm = self.page("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
        _, _, again = self.page("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
        self.assertNotEqual(c1.split(";")[0], c2.split(";")[0])
        self.assertEqual((confirm["status"], confirm["reason"], again["reason"]), ("refused", "not_yours", "not_yours"))
        self.assertEqual(len(self.system._customers) - before, 1)
        counts = funnel(self.state_dir)
        self.assertEqual(counts["cookie"]["orphaned"], 1, "one abandoned customer, counted once")
        self.assertEqual({kind: row["orphaned"] for kind, row in counts.items() if kind != "cookie"},
                         dict.fromkeys(("front_door", "poppy", "token"), 0))

    def test_other_callers_confirming_a_strangers_quote_orphan_nothing(self):
        self.start_http()
        cookie = self.visitor()
        _, _, quote = self.page("quote", {"service": "S1", "start": self.start, "name": "Kept Guest",
                                          "email": "kept@example.test"}, cookie=cookie)
        self.as_poppy(session("not-the-owner"))
        self.assertEqual(self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})["reason"],
                         "not_yours")
        self.assertEqual(self.page("confirm", {"approval_id": quote["approval_id"], "answer": "yes"},
                                   cookie=cookie)[2]["status"], "booked")
        self.assertEqual(sum(row["orphaned"] for row in funnel(self.state_dir).values()), 0)

    def orphaned(self):
        with sqlite3.connect(self.state_dir / "desk.sqlite3") as db:
            return db.execute("SELECT count(*) FROM events WHERE kind = 'orphaned'").fetchone()[0]

    def test_a_cookie_confirming_another_callers_quote_orphans_nothing(self):
        """Only a cookie's own unverified quote can be orphaned."""
        self.start_http()
        self.as_front_door("subj-a")
        door = self.tool("quote", {"service": "S1", "start": self.start, "name": "Fran Door",
                                   "email": "fran@example.test"})
        self.assertEqual(self.page("confirm", {"approval_id": door["approval_id"], "answer": "no"})[2]["reason"],
                         "customer_not_found")
        self.as_poppy(session("claimer"))
        self.assertEqual(self.claim(PHONE)["status"], "claimed")
        claimed = self.tool("quote", {"service": "S1", "start": self.start})
        self.assertEqual(self.page("confirm", {"approval_id": claimed["approval_id"], "answer": "yes"})[2]["reason"],
                         "not_yours")
        self.assertEqual(self.tool("confirm", {"approval_id": claimed["approval_id"], "answer": "yes"})["status"],
                         "booked")
        self.assertEqual(self.orphaned(), 0)
        self.assertEqual(sum(row["orphaned"] for row in funnel(self.state_dir).values()), 0)

    def test_a_cookie_that_claimed_its_customer_orphans_nothing(self):
        """The quote came from a cookie, but its binding is verified: the customer existed before the visit."""
        self.start_http()
        cookie = self.visitor()
        self.assertEqual(self.page("claim_start", {"phone": PHONE}, cookie=cookie)[2]["status"], "code_sent")
        self.assertEqual(self.page("claim_finish", {"phone": PHONE, "code": self.code_for(PHONE)},
                                   cookie=cookie)[2]["status"], "claimed")
        _, _, quote = self.page("quote", {"service": "S1", "start": self.start}, cookie=cookie)
        self.assertEqual(self.page("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})[2]["reason"],
                         "not_yours")
        self.assertEqual(self.orphaned(), 0)


class OlderStateTests(unittest.TestCase):
    def test_only_https_drops_port_443(self):
        for url, domain in (("http://127.0.0.1:443", "127.0.0.1:443"), ("https://book.example.test:443",
                                                                         "book.example.test")):
            with self.subTest(url=url):
                server = SimpleNamespace(settings=SimpleNamespace(listen={"host": "127.0.0.1"}, public_url=url,
                                                                  business_name="Shop"), server_port=443)
                document = _DeskHTTP.poppy(server)
                self.assertEqual(document["organization"]["domain"], domain)
                self.assertEqual(document["apis"][0]["url"], f"{url.partition(':')[0]}://{domain}/mcp")
        server.settings.public_url = None
        self.assertEqual(_DeskHTTP.poppy(server)["apis"][0]["url"], "http://127.0.0.1:443/mcp")

    def test_reference_states_the_cookie_and_text_stub_limits(self):
        reference = " ".join((DESK / "REFERENCE.md").read_text(encoding="utf-8").split())
        self.assertNotIn("never logged", reference)
        for text in ("same site", "third-party cookies", "not been tested in a real browser", "`orphaned`",
                     "testing only", "`localhost` and `127.0.0.1`", "403"):
            self.assertIn(text, reference)
        self.assertIsNone(re.search(r"From any other origin[^.]*signed out", reference))

    def test_reference_says_to_start_from_a_fresh_state_folder(self):
        """Rows written before the fix keep contact details."""
        reference = " ".join((DESK / "REFERENCE.md").read_text(encoding="utf-8").split())
        self.assertRegex(reference, r"fresh state folder[^.]*never reuse[^.]*pre-0\.6[^.]*pre-release")


def load_tests(loader, standard, pattern):
    # Run only this file's checks, not the fixtures' own tests.
    cases = (JournalPrivacyTests, TextStubTests, EasyAppointmentsSharedPhone, DroppedCookieTests, OlderStateTests)
    return unittest.TestSuite(case(name) for case in cases for name in vars(case) if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
