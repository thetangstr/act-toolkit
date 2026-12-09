"""Contract C1: guest identity, the caller's reference, and cross-assistant claims."""

import base64
import hmac
import json
import logging
import re
import secrets
import tempfile
import unittest
from dataclasses import replace
from email.message import Message
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path

from actdesk import server
from actdesk.journal import Journal
from actdesk.settings import SettingsError, load_settings
from actdesk.testing.poppy_agent import PoppyAgent
from actdesk.tests.test_desk_book import DeskFixture
from actdesk.tests import test_server


NEEDS_REFERENCE = {
    "quote": {"service": "S1", "start": "2030-03-12T10:15:00+00:00"},
    "confirm": {"approval_id": "unknown", "answer": "yes"},
    "my_bookings": {},
    "status": {"reference": "B1"},
    "claim_start": {"phone": "+15550100"},
    "claim_finish": {"phone": "+15550100", "code": "000000"},
}
PHONE = "+15550100"
BUSINESS = "test-studio"


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def assertion(secret, ref=None, *, now, aud=BUSINESS, iat=None, exp=None, jti=None, **payload):
    """A front-door assertion (ACT-Door-Assertion): base64url JSON, a dot, base64url HMAC-SHA256."""
    iat = int(now) if iat is None else iat
    payload = {"v": 1, "aud": aud, **({"ref": ref} if ref is not None else {}), "iat": iat,
               "exp": iat + 60 if exp is None else exp, "jti": jti or secrets.token_urlsafe(16), **payload}
    return signed(secret, b64(json.dumps(payload).encode()))


def signed(secret, body):
    """Sign a payload part as sent: HMAC-SHA256(secret, "act-door/v1\\0" + body)."""
    return body + "." + b64(hmac.new(secret.encode(), b"act-door/v1\0" + body.encode(), sha256).digest())


def session(label):
    """A Poppy user ID named for the test. The fixture signs a fresh Session JWT for it on each request."""
    return f"usr_{label}"


class GuestFixture(DeskFixture):
    _base = test_server.ServerTests
    tool, book_http = _base.tool, _base.book_http

    def setUp(self):
        super().setUp()
        self.directory = Path(self.settings.state_dir)
        self.identity_file = self.directory / "identities.json"
        self.state_dir = self.directory / "journal"
        self.identity_value = secrets.token_urlsafe(24)
        identity = {"alias": "visitor", "name": "Visitor", "email": self.c1["email"], "phone": ""}
        self.identity_file.write_text(json.dumps({self.identity_value: identity}), encoding="utf-8")
        self.settings = replace(self.settings, state_dir=str(self.state_dir), listen_port=0,
                                identity_path=str(self.identity_file))
        self.sequence = 0
        self.raw = []
        self.secret = secrets.token_urlsafe(24)
        self.settings = replace(self.settings, identity={"kind": "guest", "front_door_business": BUSINESS},
                                front_door_secret=self.secret)
        self.phoebe = self.system.create_customer({"name": "Phoebe", "email": "p@example.test", "phone": PHONE})
        self.headers, self.poppy_user = {}, None
        self.agent = PoppyAgent(self.clock)
        self.addCleanup(self.agent.close)

    def start_http(self, adapter=None, listed=True):
        """Start the desk. Unless `listed` is False, a guest desk also accepts this test's Poppy agent."""
        identity = self.settings.identity
        if listed and "poppy_agents" not in identity:
            self.settings = replace(self.settings, identity={**identity, "poppy_agents": [self.agent.client_id]})
        self._base.start_http(self, adapter)

    def poppy(self, user):
        """Headers for one request as `user` of this test's agent: a fresh Session JWT and Poppy-Version."""
        return {"Poppy-Session": self.agent.session(f"http://127.0.0.1:{self.port}", user), "Poppy-Version": "1.0"}

    def request(self, method, params=None, *, authenticated=False, notify=False):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   **{name: value() if callable(value) else value for name, value in self.headers.items()},
                   **(self.poppy(self.poppy_user) if self.poppy_user is not None else {})}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.identity_value
        self.sequence += 1
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            body["id"] = self.sequence
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request("POST", "/mcp", json.dumps(body), headers=headers)
            response = connection.getresponse()
            data = response.read()
            self.raw.append(data.decode())
            return response.status, None, json.loads(data) if data else None
        finally:
            connection.close()

    def as_poppy(self, user):
        self.headers, self.poppy_user = {}, user

    def as_front_door(self, subject, secret=None):
        """Call through the front door: each request carries a fresh assertion for this subject."""
        self.headers, self.poppy_user = {"ACT-Door-Assertion": lambda: assertion(secret or self.secret, subject, now=self.now)}, None

    def as_token(self, **extra):
        self.headers, self.poppy_user = {"Authorization": "Bearer " + self.identity_value, **extra}, None

    def outbox(self):
        with Journal(self.state_dir).transaction() as db:
            return [dict(row) for row in db.execute("SELECT phone, body FROM outbox ORDER BY id")]

    def code_for(self, phone):
        body = [row["body"] for row in self.outbox() if row["phone"] == phone][-1]
        return re.search(r"\b(\d{6})\b", body).group(1)

    def claim(self, phone=PHONE):
        self.assertEqual(self.tool("claim_start", {"phone": phone})["status"], "code_sent")
        return self.tool("claim_finish", {"phone": phone, "code": self.code_for(phone)})

    def wrong(self, code):
        return f"{(int(code) + 1) % 1_000_000:06d}"

    def guest_booking(self, session, email, start=None):
        self.as_poppy(session)
        quote = self.tool("quote", {"service": "S1", "start": start or self.start,
                                    "name": "New Guest", "email": email})
        return self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})


class GuestTests(GuestFixture):
    def test_reference_order_front_door_then_poppy_then_token(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_token()
        own = self.book_http()["reference"]
        self.as_poppy(session("poppy-1"))
        poppy = self.tool("confirm", {"answer": "yes", "approval_id": self.tool("quote", {
            "service": "S1", "start": f"{self.day}T11:15:00+00:00", "name": "Pat", "email": "pat@example.test",
        })["approval_id"]})["reference"]
        self.as_front_door("subject-1")
        door = self.tool("confirm", {"answer": "yes", "approval_id": self.tool("quote", {
            "service": "S1", "start": "2030-03-13T10:15:00+00:00", "name": "Dora", "email": "dora@example.test",
        })["approval_id"]})["reference"]

        def seen():
            return [booking["reference"] for booking in self.tool("my_bookings")["bookings"]]

        self.as_token()
        self.assertEqual(seen(), [own])
        self.as_poppy(session("poppy-1"))
        self.assertEqual(seen(), [poppy])
        # G3a: a Session JWT sent with a bearer token is not a Poppy caller. The desk issues Personal Agents no
        # access tokens, so it can't check 5.3's binding of the token to the agent; the token decides.
        self.as_token()
        self.poppy_user = session("poppy-1")
        self.assertEqual(seen(), [own])
        self.as_front_door("subject-1")
        self.poppy_user = session("poppy-1")
        self.assertEqual(seen(), [door])

    def test_without_a_reference_only_offerings_and_availability_work(self):
        self.start_http()
        self.assertEqual(self.request("initialize", {"protocolVersion": "2025-06-18"})[0], 200)
        _, _, listed = self.request("tools/list")
        self.assertTrue({"claim_start", "claim_finish"} <= {tool["name"] for tool in listed["result"]["tools"]})
        self.assertIn("services", self.tool("offerings"))
        self.assertIn("slots", self.tool("availability", {"service": "S1", "day_from": self.day, "day_to": self.day}))
        for name, args in NEEDS_REFERENCE.items():
            with self.subTest(name=name):
                result = self.tool(name, args)
                self.assertEqual((result["status"], result["reason"]), ("refused", "customer_ref_required"))
        self.assertEqual(self.outbox(), [])

    def test_quote_creates_a_guest_from_supplied_details_and_binds_it(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_poppy(session("fresh-session"))
        quote = {"service": "S1", "start": self.start}
        for details in ({}, {"name": "Nia"}, {"email": "nia@example.test"}):
            with self.subTest(details=details):
                refused = self.tool("quote", {**quote, **details})
                self.assertEqual(refused.get("reason"), "contact_required")
        self.assertIsNone(self.system.find_customer({"email": "nia@example.test"}))
        offer = self.tool("quote", {**quote, "name": "Nia", "email": "nia@example.test"})
        booked = self.tool("confirm", {"approval_id": offer["approval_id"], "answer": "yes"})
        self.assertEqual(booked["status"], "booked")
        nia = self.system.find_customer({"email": "nia@example.test"})
        self.assertEqual((nia["name"], self.system.get(booked["reference"])["customer"]), ("Nia", nia["id"]))
        self.assertEqual([b["reference"] for b in self.tool("my_bookings")["bookings"]], [booked["reference"]])
        self.tool("quote", {**quote, "start": f"{self.day}T11:15:00+00:00", "name": "Nia", "phone": "+15550199"})
        self.assertIsNone(self.system.find_customer({"phone": "+15550199"}))

    def test_quote_details_never_bind_an_existing_customer(self):
        """G6 changed this: in create mode, an existing customer's details make a new customer, as unknown ones do."""
        self.system.add_booking(self.slot, self.phoebe["id"])
        later = {"service": "S1", "start": f"{self.day}T11:15:00+00:00", "name": "Phoebe"}
        for case, (customers, contact) in enumerate((("create", {"email": "p@example.test"}), ("create", {"phone": PHONE}),
                                                     ("existing_only", {"email": "p@example.test"}),
                                                     ("existing_only", {"email": "someone@example.test"}))):
            with self.subTest(customers=customers, contact=contact):
                self.settings = replace(self.settings, customers=customers)
                self.start_http()
                self.as_poppy(session(f"intruder-{case}"))
                result = self.tool("quote", {**later, **contact})
                if customers == "create":
                    self.assertIn("approval_id", result)
                else:
                    self.assertEqual(result.get("reason"), "claim_required")
                    self.assertIn("claim_start", result.get("message", ""))
                self.assertEqual(self.tool("my_bookings"), {"bookings": []})
        self.assertEqual(len(self.system._customers), 6)  # c1 to c3, Phoebe, and one new customer per create quote
        self.assertIsNone(self.system.find_customer({"email": "someone@example.test"}))

    def test_claim_links_a_new_assistant_to_the_phone_owners_bookings(self):
        own = self.system.add_booking(self.slot, self.phoebe["id"])["reference"]
        self.start_http()
        self.as_poppy(session("second-assistant"))
        self.assertEqual(self.tool("status", {"reference": own})["reason"], "not_yours")
        started = self.tool("claim_start", {"phone": PHONE})
        self.assertEqual(started["status"], "code_sent")
        self.assertEqual(len(self.outbox()), 1)
        self.assertIn("Never share this code.", self.outbox()[0]["body"])
        code = self.code_for(PHONE)
        self.assertRegex(code, r"^\d{6}$")
        claimed = self.tool("claim_finish", {"phone": PHONE, "code": code})
        self.assertEqual(claimed["status"], "claimed")
        self.assertEqual([b["reference"] for b in self.tool("my_bookings")["bookings"]], [own])
        self.assertEqual(self.tool("status", {"reference": own})["status"], "booked")
        self.as_front_door("oauth-subject")
        self.now += 60  # the backoff between two codes for one number
        self.assertEqual(self.claim()["status"], "claimed")
        cancel = self.tool("quote", {"kind": "cancel", "reference": own})
        self.assertEqual(self.tool("confirm", {"approval_id": cancel["approval_id"], "answer": "yes"})["status"],
                         "cancelled")

    def test_unknown_phone_gets_the_same_answer_and_no_message(self):
        self.start_http()
        self.as_poppy(session("prober"))
        known = self.tool("claim_start", {"phone": PHONE})
        unknown = self.tool("claim_start", {"phone": "+15550999"})
        self.assertEqual(known, unknown)
        self.assertEqual([row["phone"] for row in self.outbox()], [PHONE])
        for code in ("000000", "123456"):
            self.assertEqual(self.tool("claim_finish", {"phone": "+15550999", "code": code})["status"], "refused")

    def test_code_cannot_be_brute_forced_past_five_tries(self):
        self.start_http()
        self.as_poppy(session("guesser"))
        self.tool("claim_start", {"phone": PHONE})
        code = self.code_for(PHONE)
        for attempt in range(5):
            result = self.tool("claim_finish", {"phone": PHONE, "code": self.wrong(code)})
            self.assertEqual((result["status"], result["reason"]), ("refused", "claim_invalid"))
        locked = self.tool("claim_finish", {"phone": PHONE, "code": code})
        self.assertEqual((locked["status"], locked["reason"]), ("refused", "claim_locked"))
        again = self.tool("claim_start", {"phone": PHONE})
        self.assertEqual(again.get("reason"), "claim_pending")
        self.assertEqual(len(self.outbox()), 1)
        self.as_poppy(session("other-guesser"))
        self.assertEqual(self.tool("claim_start", {"phone": PHONE}).get("reason"), "claim_pending")
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": code})["status"], "refused")
        self.assertEqual(self.tool("my_bookings"), {"bookings": []})

    def test_code_expires_after_ten_minutes(self):
        self.start_http()
        self.as_poppy(session("slow"))
        self.tool("claim_start", {"phone": PHONE})
        code = self.code_for(PHONE)
        self.now += 601
        result = self.tool("claim_finish", {"phone": PHONE, "code": code})
        self.assertEqual((result["status"], result["reason"]), ("refused", "claim_expired"))
        self.assertEqual(self.claim()["status"], "claimed")

    def test_used_code_cannot_be_replayed(self):
        self.start_http()
        self.as_poppy(session("first"))
        self.tool("claim_start", {"phone": PHONE})
        code = self.code_for(PHONE)
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": code})["status"], "claimed")
        for label in ("first", "replayer"):
            with self.subTest(session=label):
                self.as_poppy(session(label))
                self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": code})["status"], "refused")
        self.assertEqual(self.tool("my_bookings"), {"bookings": []})

    def test_another_reference_cannot_finish_someone_elses_claim(self):
        self.start_http()
        self.as_poppy(session("owner"))
        self.tool("claim_start", {"phone": PHONE})
        code = self.code_for(PHONE)
        self.as_poppy(session("thief"))
        for _ in range(6):
            self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": code})["reason"], "claim_invalid")
        self.as_poppy(session("owner"))
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": code})["status"], "claimed")

    def test_a_claim_drops_unverified_links_made_with_someone_elses_details(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_poppy(session("squatter"))
        offer = self.tool("quote", {"service": "S1", "start": self.start, "name": "Vic", "email": "vic@example.test",
                                    "phone": "+15550177"})
        self.assertIn("approval_id", offer)
        self.as_poppy(session("vic"))
        self.assertEqual(self.claim("+15550177")["status"], "claimed")
        booked = self.guest_booking(session("vic"), "vic@example.test", f"{self.day}T11:15:00+00:00")["reference"]
        self.as_poppy(session("squatter"))
        self.assertEqual(self.tool("my_bookings"), {"bookings": []})
        self.assertEqual(self.tool("status", {"reference": booked})["reason"], "not_yours")
        self.assertEqual(self.tool("confirm", {"approval_id": offer["approval_id"], "answer": "yes"})["status"],
                         "refused")

    def test_claims_are_keyed_by_the_matched_customer_whatever_the_number_typed(self):
        last_seven = lambda phone: "".join(filter(str.isdigit, phone))[-7:]
        self.system.find_customer_by_phone = lambda phone: next(
            (dict(c) for c in self.system._customers.values() if c["phone"] and last_seven(c["phone"]) == last_seven(phone)),
            None)
        self.start_http()
        self.as_poppy(session("formats"))
        self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
        code = self.code_for(PHONE)
        for variant in ("555-0100", "+44 555 0100", "1-555-0100"):
            self.assertEqual(self.tool("claim_start", {"phone": variant}).get("reason"), "claim_pending")
        self.assertEqual([row["phone"] for row in self.outbox()], [PHONE])
        self.assertEqual(self.tool("claim_finish", {"phone": "555 0100", "code": code})["status"], "claimed")

    def test_wrong_reference_cannot_see_or_change_another_customers_booking(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        theirs = self.guest_booking(session("victim"), "victim@example.test")["reference"]
        self.as_poppy(session("victim"))
        with Journal(self.state_dir).transaction() as db:  # changes need a verified binding
            db.execute("UPDATE guests SET verified = 1")
        approval = self.tool("quote", {"kind": "cancel", "reference": theirs})["approval_id"]
        self.guest_booking(session("attacker"), "attacker@example.test", f"{self.day}T11:15:00+00:00")
        self.as_poppy(session("attacker"))
        with Journal(self.state_dir).transaction() as db:
            db.execute("UPDATE guests SET verified = 1")
        self.assertNotIn(theirs, [b["reference"] for b in self.tool("my_bookings")["bookings"]])
        self.assertEqual(self.tool("status", {"reference": theirs})["reason"], "not_yours")
        for kind in ("change", "cancel"):
            result = self.tool("quote", {"kind": kind, "reference": theirs, "start": f"{self.day}T12:00:00+00:00"})
            self.assertEqual(result.get("reason"), "not_yours")
        self.assertEqual(self.tool("confirm", {"approval_id": approval, "answer": "yes"})["status"], "refused")
        self.assertTrue(self.system.get(theirs)["live"])

    def test_forged_customer_ref_without_the_secret_is_ignored(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        self.as_front_door("victim-subject")
        offer = self.tool("quote", {"service": "S1", "start": self.start, "name": "V", "email": "v@example.test"})
        theirs = self.tool("confirm", {"approval_id": offer["approval_id"], "answer": "yes"})["reference"]

        self.headers = {"ACT-Customer-Ref": "victim-subject"}
        self.assertEqual(self.tool("my_bookings")["reason"], "customer_ref_required")
        self.as_front_door("victim-subject", secret="not-the-secret")
        self.assertEqual(self.tool("my_bookings")["reason"], "customer_ref_required")
        self.as_token(**{"ACT-Customer-Ref": "victim-subject"})
        self.assertNotIn(theirs, [b["reference"] for b in self.tool("my_bookings")["bookings"]])
        self.as_poppy(session("someone"))
        self.headers["ACT-Customer-Ref"] = "victim-subject"
        self.assertEqual(self.tool("status", {"reference": theirs})["reason"], "not_yours")

    def test_code_never_reaches_logs_results_or_the_event_journal(self):
        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        root = logging.getLogger()
        keep, level = Keep(logging.DEBUG), root.level
        root.addHandler(keep)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, keep)
        self.addCleanup(root.setLevel, level)
        self.start_http()
        self.as_poppy(session("careful"))
        self.tool("claim_start", {"phone": PHONE})
        code = self.code_for(PHONE)
        self.tool("claim_finish", {"phone": PHONE, "code": self.wrong(code)})
        self.tool("claim_finish", {"phone": PHONE, "code": code})
        self.tool("claim_finish", {"phone": PHONE, "code": code})
        with Journal(self.state_dir).transaction() as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            stored = [json.dumps([list(row) for row in db.execute(f"SELECT * FROM {table}")])
                      for table in tables if table != "outbox"]
        for place, values in (("logs", records), ("results", self.raw), ("journal", stored)):
            with self.subTest(place=place):
                self.assertFalse([value for value in values if code in value])

    def test_sms_provider_is_pluggable_through_the_extension(self):
        (self.directory / "texting.py").write_text(
            "sent = []\n"
            "def register(desk):\n"
            "    return []\n"
            "def send_sms(phone, text):\n"
            "    sent.append((phone, text))\n",
            encoding="utf-8",
        )
        self.settings = replace(self.settings, extensions="texting", config_dir=str(self.directory))
        self.start_http()
        self.as_poppy(session("plugged"))
        self.tool("claim_start", {"phone": PHONE})
        from texting import sent
        (phone, text), = sent
        self.assertEqual((phone, self.outbox()), (PHONE, []))
        self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": re.search(r"\d{6}", text)[0]})["status"],
                         "claimed")

    def test_caller_kind_names_the_source_of_a_screened_reference(self):
        from actdesk.server import caller_kind

        def headers(**values):
            message = Message()
            for name, value in values.items():
                message[name.replace("_", "-")] = value
            return message

        self.assertIsNone(caller_kind(headers()))
        self.assertEqual(caller_kind(headers(Authorization="Bearer x")), "token")
        self.assertEqual(caller_kind(headers(Authorization="Bearer x", Poppy_Session="p")), "poppy")
        self.assertEqual(caller_kind(headers(Authorization="Bearer x", ACT_Customer_Ref="s", Poppy_Session="p")),
                         "front_door")

    def test_bearer_file_desks_ignore_guest_headers(self):
        self.settings = replace(self.settings, identity={"kind": "bearer_file"}, front_door_secret=self.secret)
        self.start_http()
        self.as_poppy(session("guest"))
        self.assertEqual(self.request("tools/list")[0], 401)
        self.as_front_door("subject")
        self.assertEqual(self.request("tools/list")[0], 401)
        self.as_token()
        self.poppy_user = session("guest")
        _, _, listed = self.request("tools/list")
        self.assertNotIn("claim_start", {tool["name"] for tool in listed["result"]["tools"]})

    def test_claim_codes_back_off_and_stop_at_five_a_day_per_phone(self):
        self.start_http()
        self.as_poppy(session("patient"))
        first = self.now
        for wait in (60, 120, 240, 480):
            self.assertEqual(self.claim()["status"], "claimed")
            self.assertEqual(self.tool("claim_start", {"phone": PHONE}).get("retry_after"), wait)
            self.now += wait - 1
            self.assertEqual(self.tool("claim_start", {"phone": PHONE}).get("reason"), "claim_pending")
            self.now += 1
        self.assertEqual(self.claim()["status"], "claimed")
        held = self.tool("claim_start", {"phone": PHONE})
        self.assertEqual((held.get("reason"), held.get("retry_after")), ("claim_locked", first + 86400 - self.now))
        self.assertEqual(len(self.outbox()), 5)
        self.now = first + 86400
        self.assertEqual(self.claim()["status"], "claimed")

    def test_wrong_tries_count_across_codes_and_lock_the_phone_for_a_day(self):
        self.start_http()
        self.as_poppy(session("guesser"))
        for wrong in (5, 4, 1):
            self.assertEqual(self.tool("claim_start", {"phone": PHONE})["status"], "code_sent")
            code = self.code_for(PHONE)
            for _ in range(wrong):
                self.assertEqual(self.tool("claim_finish", {"phone": PHONE, "code": self.wrong(code)})["reason"],
                                 "claim_invalid")
            self.now += 601 if wrong > 1 else 0
        locked = self.tool("claim_finish", {"phone": PHONE, "code": code})
        self.assertEqual((locked["reason"], locked["retry_after"]), ("claim_locked", 86400))
        for label in ("guesser", "someone-else"):
            self.as_poppy(session(label))
            self.assertEqual(self.tool("claim_start", {"phone": PHONE}).get("reason"), "claim_locked")
        self.assertEqual(self.tool("my_bookings"), {"bookings": []})
        self.now += 86400
        self.assertEqual(self.claim()["status"], "claimed")

    def test_claim_limits_answer_the_same_for_unknown_numbers(self):
        self.start_http()
        start, answers = self.now, {}
        for phone in (PHONE, "+15550999"):
            self.now = start
            self.as_poppy(session(f"prober-{phone[1:]}"))
            answers[phone] = seen = []
            for _ in range(4):
                seen.append(self.tool("claim_start", {"phone": phone}))
                wrong = self.wrong(self.code_for(PHONE)) if phone == PHONE else "123456"
                seen += [self.tool("claim_finish", {"phone": phone, "code": wrong}) for _ in range(5)]
                self.now += 601
        self.assertEqual(answers[PHONE], answers["+15550999"])
        self.assertIn("claim_locked", {answer.get("reason") for answer in answers[PHONE]})

    def test_desk_caps_texts_per_hour_counting_codes_for_unknown_numbers_too(self):
        other = self.system.create_customer({"name": "C", "email": "", "phone": "+15550110"})["phone"]
        self.settings = replace(self.settings, identity={"kind": "guest", "texts_per_hour": 2})
        self.start_http()
        self.as_poppy(session("texter"))
        self.assertEqual([self.tool("claim_start", {"phone": phone})["status"] for phone in (PHONE, "+15550999")],
                         ["code_sent", "code_sent"])
        for phone in (other, "+15550998"):
            refused = self.tool("claim_start", {"phone": phone})
            self.assertEqual((refused.get("reason"), refused.get("retry_after")), ("rate_limited", 3600))
        self.assertEqual(len(self.outbox()), 1)
        self.now += 3600
        self.assertEqual(self.tool("claim_start", {"phone": other})["status"], "code_sent")

    def test_a_reference_creates_at_most_three_customers_a_day(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        enrol = {"service": "S1", "start": self.start, "name": "Sam"}
        for count in range(3):
            self.as_poppy(session("squatter"))
            self.assertIn("approval_id", self.tool("quote", {**enrol, "phone": f"+1555020{count}"}))
            self.as_poppy(session(f"owner-{count}"))  # the real owner's claim drops the squatter's link
            self.assertEqual(self.claim(f"+1555020{count}")["status"], "claimed")
        self.as_poppy(session("squatter"))
        refused = self.tool("quote", {**enrol, "phone": "+15550203"})
        self.assertEqual(refused.get("reason"), "rate_limited")
        self.assertGreater(refused.get("retry_after", 0), 0)
        self.now += 86400
        self.assertIn("approval_id", self.tool("quote", {**enrol, "phone": "+15550203"}))

    def test_an_unsigned_poppy_session_is_signed_out(self):
        """G3a replaces the 0.6 rule that took any 22 to 256 URL-safe characters: only a verified Session JWT counts."""
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        enrol = {"service": "S1", "start": self.start, "name": "Sam", "email": "sam@example.test"}
        for value in ("a" * 21, "a" * 21 + ".", "1", "a" * 22, "Az09_-" * 4, "a" * 256):
            with self.subTest(session=value):
                self.headers, self.poppy_user = {"Poppy-Session": value, "Poppy-Version": "1.0"}, None
                self.assertEqual(self.tool("quote", enrol).get("reason"), "customer_ref_required")
        self.as_poppy(session("signed"))
        self.assertNotEqual(self.tool("my_bookings").get("reason"), "customer_ref_required")

    def test_references_are_stored_only_as_keyed_hashes(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        poppy, subject = secrets.token_urlsafe(24), "door-subject-" + secrets.token_urlsafe(8)
        booked = self.guest_booking(poppy, "pia@example.test")["reference"]
        self.as_front_door(subject)
        self.tool("quote", {"service": "S1", "start": f"{self.day}T11:15:00+00:00", "name": "D", "email": "d@example.test"})
        self.as_poppy(poppy)
        self.tool("claim_start", {"phone": PHONE})
        with Journal(self.state_dir).transaction() as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            stored = json.dumps([[list(row) for row in db.execute(f"SELECT * FROM {table}")] for table in tables])
        self.assertNotIn(poppy, stored)
        self.assertNotIn(subject, stored)
        key = self.state_dir / "guest.key"
        self.assertEqual((key.stat().st_mode & 0o777, len(key.read_bytes())), (0o600, 32))
        self.start_http()  # a restarted desk reads the same key, so the reference still resolves
        self.as_poppy(poppy)
        self.assertEqual([b["reference"] for b in self.tool("my_bookings")["bookings"]], [booked])
        key.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "guest.key is damaged"):
            server.Guests(Journal(self.state_dir), self.system, enabled=True, secret=None, send=None,
                          clock=self.clock, business_name="", limits={})

    def test_a_signed_out_front_door_call_ignores_poppy_even_when_its_ref_is_unusable(self):
        self.settings = replace(self.settings, customers="create")
        self.start_http()
        victim = session("victim")
        booked = self.guest_booking(victim, "victim@example.test")["reference"]
        self.headers, self.poppy_user = {"ACT-Door-Assertion": lambda: assertion(self.secret, now=self.now)}, victim
        self.assertEqual(self.tool("my_bookings").get("reason"), "customer_ref_required")
        for subject in ("subject with space", "s" * 257):
            with self.subTest(subject=subject[:20]):
                self.as_front_door(subject)
                self.assertEqual(self.tool("my_bookings").get("reason"), "customer_ref_required")
                self.poppy_user = victim  # a signed Poppy session; still a signed-out front-door call
                self.assertEqual(self.tool("my_bookings").get("reason"), "customer_ref_required")


class GuestSettingsTests(unittest.TestCase):
    def load(self, identity, env):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = {
            "business_name": "Test Studio", "zone": "Europe/Lisbon", "services_wording": {},
            "rules_text": "Rules.", "payment_text": "Pay at the visit.", "notice_minutes": 0,
            "identity": identity, "approval_routes": ["relayed_yes"], "state_dir": "state",
            "listen": {"host": "127.0.0.1", "port": 0}, "adapter": {"module": "a:B", "settings": {}},
        }
        (directory / "desk.json").write_text(json.dumps(config), encoding="utf-8")
        return load_settings(str(directory / "desk.json"), env)

    def test_guest_identity_reads_the_front_door_secret_from_the_environment_only(self):
        secret = secrets.token_urlsafe(24)
        door = {"kind": "guest", "front_door_secret_env": "DESK_DOOR", "front_door_business": BUSINESS}
        settings = self.load(door, {"DESK_DOOR": secret})
        self.assertEqual((settings.front_door_secret, settings.identity_path), (secret, None))
        self.assertNotIn(secret, repr(settings))
        self.assertIsNone(self.load({"kind": "guest"}, {}).front_door_secret)
        with self.assertRaisesRegex(SettingsError, "front_door_secret_env"):
            self.load(door, {})
        with self.assertRaises(SettingsError):
            self.load({"kind": "guest", "front_door_secret": secret}, {})

    def test_guest_limits_are_positive_integers(self):
        settings = self.load({"kind": "guest", "texts_per_hour": 5, "new_customers_per_hour": 7}, {})
        self.assertEqual((settings.identity["texts_per_hour"], settings.identity["new_customers_per_hour"]), (5, 7))
        for limit in ("texts_per_hour", "new_customers_per_hour"):
            for value in (0, -1, "5", 2.5, True):
                with self.subTest(limit=limit, value=value), self.assertRaisesRegex(SettingsError, limit):
                    self.load({"kind": "guest", limit: value}, {})
