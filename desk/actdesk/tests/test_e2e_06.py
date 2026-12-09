"""Desk 0.6 end to end: a guest desk over HTTP on the Shopmonkey fake, driven through each caller kind: the front
door with signed assertions, Poppy with Session JWTs signed by a listed test agent, and the page cookie."""

import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from base64 import urlsafe_b64decode, urlsafe_b64encode
from contextlib import closing
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Thread
from unittest.mock import patch
from zoneinfo import ZoneInfo

from actdesk.adapters.shopmonkey import Shopmonkey
from actdesk.server import serve
from actdesk.settings import Settings
from actdesk.testing.poppy_agent import PoppyAgent
from actdesk.testing.shopmonkey_fake import seeded
from actdesk.tests.test_guest import BUSINESS, assertion

ROOT = Path(__file__).resolve().parents[2]
ZONE = "America/Chicago"
TOKEN_ENV = "ACTDESK_TEST_SHOPMONKEY_TOKEN"
PAGE = "https://shop.example"
WEEK = {day: ["08:00", "17:00"] for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        token = secrets.token_urlsafe(16)
        self.fake = seeded(token)
        url = self.enterContext(self.fake.serve())
        self.enterContext(patch.dict(os.environ, {TOKEN_ENV: token}))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service = next(row["id"] for row in self.fake.canned.values() if row["bookable"])
        adapter = Shopmonkey({
            "token_env": TOKEN_ENV, "base_url": url, "zone": ZONE, "bays": 1, "hours": WEEK, "slot_minutes": 30,
            "service_minutes": {self.service: 60}, "lock_file": str(self.folder / "write.lock"),
        })
        self.door_secret = secrets.token_urlsafe(24)
        self.offset = 0.0
        self.agent = PoppyAgent(lambda: time.time() + self.offset)
        self.addCleanup(self.agent.close)
        self.settings = Settings(
            business_name="Test Tires", zone=ZONE, services_wording={}, rules_text="Give us a day's notice.",
            payment_text="Pay at the shop.", notice_minutes=1440, smtp=None,
            identity={"kind": "guest", "front_door_business": BUSINESS, "poppy_agents": [self.agent.client_id]},
            approval_routes=["relayed_yes"], request_id_meta_key=None, state_dir=str(self.folder / "state"),
            listen={"host": "127.0.0.1"}, adapter={}, extensions=None, listen_port=0, customers="create",
            front_door_secret=self.door_secret, allowed_origins=(PAGE,),
        )
        ready = Queue()
        Thread(target=serve, args=(self.settings, adapter),
               kwargs={"ready": ready.put, "clock": lambda: time.time() + self.offset}, daemon=True).start()
        server = ready.get(timeout=5)
        self.port = server.server_port
        self.addCleanup(server.shutdown)
        self.cookie = None
        self.days = [(datetime.now(ZoneInfo(ZONE)).date() + timedelta(days=offset)).isoformat()
                     for offset in (3, 4, 5)]

    # Callers ---------------------------------------------------------------------------------------------------

    def front_door(self, subject):
        """A caller that sends a fresh signed assertion for this subject on every call, as the front door does."""
        return lambda: {"ACT-Door-Assertion": assertion(self.door_secret, subject, now=time.time() + self.offset)}

    def poppy(self, user):
        """A caller signing a fresh Session JWT for each request, as a Personal Agent does."""
        return lambda: {"Poppy-Session": self.agent.session(f"http://127.0.0.1:{self.port}", user),
                        "Poppy-Version": "1.0"}

    def page(self):
        headers = {"Origin": PAGE}
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def raw(self, caller, name, arguments=None):
        """One tools/call: the HTTP status and the reply's JSON."""
        headers = caller() if callable(caller) else caller
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments or {}}})
        connection = HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request("POST", "/mcp", body, headers={
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers})
            response = connection.getresponse()
            data = json.loads(response.read())
            if set_cookie := response.getheader("Set-Cookie"):
                self.assertEqual(headers.get("Origin"), PAGE, "only a listed page gets a cookie")
                self.cookie = set_cookie.split(";")[0]
        finally:
            connection.close()
        return response.status, data

    def call(self, caller, name, arguments=None):
        status, data = self.raw(caller, name, arguments)
        self.assertEqual(status, 200, data)
        return data["result"]["structuredContent"]

    # Journeys --------------------------------------------------------------------------------------------------

    def slots(self, caller, day):
        found = self.call(caller, "availability", {"service": self.service, "day_from": day, "day_to": day})
        return found["slots"]

    def approve(self, caller, quote, approved_by=None):
        self.assertIn("approval_id", quote, quote)
        self.assertIs(quote["at_most_once"], True)
        self.assertEqual(quote["operation"]["operation_id"], quote["approval_id"])
        answer = {"approval_id": quote["approval_id"], "answer": "yes"}
        if approved_by:
            answer["approved_by"] = approved_by
        return self.call(caller, "confirm", answer)

    def bookings(self, caller):
        return [row["reference"] for row in self.call(caller, "my_bookings").get("bookings", [])]

    def code_for(self, phone):
        with closing(sqlite3.connect(Path(self.settings.state_dir) / "desk.sqlite3")) as db:
            body = db.execute("SELECT body FROM outbox WHERE phone = ? ORDER BY id DESC", (phone,)).fetchone()[0]
        return re.search(r"\b(\d{6})\b", body).group(1)

    def claim(self, caller, phone, **extra):
        self.assertEqual(self.call(caller, "claim_start", {"phone": phone})["status"], "code_sent")
        claimed = self.call(caller, "claim_finish", {"phone": phone, "code": self.code_for(phone), **extra})
        self.assertEqual(claimed["status"], "claimed", claimed)
        return claimed

    def links(self, *command):
        """The business's links command, as a separate process on the live desk's state folder."""
        result = subprocess.run([sys.executable, "-B", "-m", "actdesk.links", "--state-dir", self.settings.state_dir,
                                 *command], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def refused_signatures(self, kind, caller, reference):
        """A replayed front-door assertion, or a forged Poppy session, never reaches the customer's bookings."""
        if kind == "front_door":
            sent = caller()
            self.assertEqual([row["reference"] for row in self.call(sent, "my_bookings")["bookings"]], [reference])
            self.assertEqual(self.call(sent, "my_bookings")["reason"], "customer_ref_required", "a replay is signed out")
        elif kind == "poppy":
            header, claims, signature = caller()["Poppy-Session"].split(".")
            payload = json.loads(urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
            forged = urlsafe_b64encode(json.dumps({**payload, "sub": "someone-else"}).encode()).rstrip(b"=").decode()
            status, data = self.raw({"Poppy-Session": f"{header}.{forged}.{signature}", "Poppy-Version": "1.0"},
                                    "my_bookings")
            self.assertEqual((status, data), (400, {"error": "invalid_session"}), "a listed agent's forgery")
            unlisted = PoppyAgent(lambda: time.time() + self.offset)
            self.addCleanup(unlisted.close)
            session = unlisted.session(f"http://127.0.0.1:{self.port}", "e2e-poppy")
            self.assertEqual(self.call({"Poppy-Session": session, "Poppy-Version": "1.0"}, "my_bookings")["reason"],
                             "customer_ref_required", "an unlisted agent's session is signed out")

    def journey(self, kind, caller, claimant, *, day, phone):
        """Book as a new guest and move; a second reference claims with sign_out_others, the business revokes it
        while it holds a cancel quote, and it claims again to cancel through an expired quote.

        A Poppy or page-cookie creator must first claim its own phone to move or cancel; both refusals
        are counted."""
        offerings = self.call(caller, "offerings")
        self.assertEqual(offerings["business_name"], "Test Tires")
        self.assertIn(self.service, [service["id"] for service in offerings["services"]])
        first, second = self.slots(caller, day)[:3:2]

        quote = self.call(caller, "quote", {"service": self.service, "start": first["start"],
                                            "name": f"Guest {kind}", "phone": phone,
                                            "email": f"{kind}@example.test"})
        booked = self.approve(caller, quote, "person")
        self.assertEqual(booked["status"], "booked", booked)
        reference = booked["reference"]
        self.assertEqual(self.bookings(caller), [reference])
        self.refused_signatures(kind, caller, reference)

        move = {"kind": "change", "reference": reference, "start": second["start"]}
        if kind in ("poppy", "cookie"):
            self.assertEqual(self.call(caller, "quote", move)["reason"], "claim_required")
            self.assertEqual(self.call(caller, "quote", {"kind": "cancel", "reference": reference})["reason"],
                             "claim_required")
            self.claim(caller, phone)
            self.offset += 3600  # past the backoff before the next code for the same number
        moved = self.approve(caller, self.call(caller, "quote", move), "agent")
        self.assertEqual(moved["status"], "changed", moved)
        self.assertEqual(self.call(caller, "status", {"reference": reference})["booking"]["start"], second["start"])

        # The customer signs every other assistant or browser out: the creator loses the booking, verified or not.
        self.assertEqual(self.bookings(claimant), [])
        self.assertEqual(self.claim(claimant, phone, sign_out_others=True)["signed_out_others"], 1)
        self.assertEqual(self.bookings(claimant), [reference])
        self.assertEqual(self.bookings(caller), [])
        self.assertEqual(self.call(caller, "status", {"reference": reference})["status"], "refused")

        # The business revokes the customer's links while the claimant holds a cancel quote: confirm is refused.
        customer = self.fake.appointments[reference]["customerId"]
        held = self.call(claimant, "quote", {"kind": "cancel", "reference": reference})
        self.assertEqual(self.links("revoke", "--customer", customer), "Revoked 1 link.")
        self.assertEqual(self.approve(claimant, held)["reason"], "not_yours")
        self.assertEqual(self.bookings(claimant), [])

        self.offset += 3600
        self.claim(claimant, phone)
        cancel = self.call(claimant, "quote", {"kind": "cancel", "reference": reference})
        self.offset += 601
        expired = self.approve(claimant, cancel)
        self.assertEqual((expired["status"], expired["reason"]), ("refused", "quote_expired"))
        cancelled = self.approve(claimant, expired["quote"])
        self.assertEqual(cancelled["status"], "cancelled", cancelled)
        self.assertEqual(self.bookings(claimant), [])

    def test_a_returning_customer_who_types_their_details_can_still_claim_their_record(self):
        """G6: quote makes a new customer even for a known contact; a claim then moves the reference to the real one."""
        jordan = next(id for id, row in self.fake.customers.items()
                      if row["emails"][0]["email"] == "jordan.customer@example.test")
        guest, phone = self.poppy("returning-e2e"), "+15550100001"
        first, second = self.slots(guest, self.days[0])[:3:2]
        quote = self.call(guest, "quote", {"service": self.service, "start": first["start"], "name": "Test Customer 1",
                                           "phone": phone, "email": "jordan.customer@example.test"})
        early = self.approve(guest, quote)["reference"]
        duplicate = self.fake.appointments[early]["customerId"]
        self.assertNotEqual(duplicate, jordan)
        self.assertEqual(self.call(guest, "claim_start", {"phone": phone})["status"], "code_sent")
        claimed = self.call(guest, "claim_finish", {"phone": phone, "code": self.code_for(phone)})
        self.assertEqual(claimed["status"], "claimed", claimed)
        self.assertEqual(self.bookings(guest), [])
        later = self.approve(guest, self.call(guest, "quote", {"service": self.service, "start": second["start"]}))
        self.assertEqual(self.fake.appointments[later["reference"]]["customerId"], jordan)
        self.assertEqual(self.fake.appointments[early]["customerId"], duplicate)

    def texts(self, phone):
        with closing(sqlite3.connect(Path(self.settings.state_dir) / "desk.sqlite3")) as db:
            return db.execute("SELECT count(*) FROM outbox WHERE phone = ?", (phone,)).fetchone()[0]

    def test_a_desk_made_customer_can_claim_after_typing_their_details_again(self):
        """Pat books through one assistant, then quotes again through another, making a duplicate."""
        phone, pat = "+15550160001", {"name": "Pat", "phone": "+15550160001", "email": "pat@example.test"}
        first, second = self.slots(self.poppy("assistant-one"), self.days[0])[:3:2]
        booked = self.approve(self.poppy("assistant-one"), self.call(self.poppy("assistant-one"), "quote", {
            "service": self.service, "start": first["start"], **pat}))["reference"]
        two = self.poppy("assistant-two")
        self.assertIn("approval_id", self.call(two, "quote", {"service": self.service, "start": second["start"], **pat}))
        self.assertEqual(self.call(two, "claim_start", {"phone": phone})["status"], "code_sent")
        self.assertEqual(self.texts(phone), 1)
        claimed = self.call(two, "claim_finish", {"phone": phone, "code": self.code_for(phone)})
        self.assertEqual(claimed["status"], "claimed", claimed)
        self.assertEqual(self.bookings(two), [booked], "the oldest record quote made is the one claimed")

    def test_one_quote_with_a_victims_phone_does_not_block_their_claim(self):
        """The attacker's duplicate is newer, so the victim's own record still gets the code."""
        phone, slot = "+15550160002", self.slots(self.poppy("victim"), self.days[0])[0]
        self.approve(self.poppy("victim"), self.call(self.poppy("victim"), "quote", {
            "service": self.service, "start": slot["start"], "name": "Vic", "phone": phone, "email": "vic@example.test"}))
        self.call(self.poppy("attacker"), "quote", {"service": self.service, "start": slot["start"], "name": "X",
                                                    "phone": phone, "email": "x@example.test"})
        self.call(self.poppy("victim-second-assistant"), "claim_start", {"phone": phone})
        self.assertEqual(self.texts(phone), 1)

    def test_claims_answer_alike_for_a_customers_number_and_a_strangers_whatever_quotes_made(self):
        """A quote with the number in between claims must not switch the claim's limits."""
        jordan = next(row["phoneNumbers"][0]["number"] for row in self.fake.customers.values()
                      if row["emails"] and row["emails"][0]["email"] == "jordan.customer@example.test")
        slot, answers = self.slots(self.poppy("prober"), self.days[0])[0], {}
        for label, phone in (("customer", jordan), ("stranger", "+15550160999")):
            prober = self.poppy(f"prober-{label}")
            seen = [self.call(prober, "claim_start", {"phone": phone}), self.call(prober, "claim_start", {"phone": phone})]
            self.call(prober, "quote", {"service": self.service, "start": slot["start"], "name": "X",
                                        "phone": phone, "email": f"probe-{label}@example.test"})
            seen += [self.call(prober, "claim_start", {"phone": phone}),
                     self.call(prober, "claim_finish", {"phone": phone, "code": "000000"})]
            answers[label] = [{**answer, "retry_after": answer.get("retry_after", 0) // 60} for answer in seen]
        self.assertEqual(answers["customer"], answers["stranger"])
        self.assertEqual(answers["customer"][2]["reason"], "claim_pending")

    def test_every_journey_through_each_caller_kind_then_the_funnel(self):
        signed_out = {}
        self.assertIn("services", self.call(signed_out, "offerings"))
        self.assertTrue(self.slots(signed_out, self.days[0]))
        self.assertEqual(self.call(signed_out, "my_bookings")["reason"], "customer_ref_required")

        self.journey("front_door", self.front_door("subject-e2e"), self.poppy("claimant-of-door"),
                     day=self.days[0], phone="+15550170001")
        self.journey("poppy", self.poppy("e2e-poppy"), self.page, day=self.days[1], phone="+15550170002")
        self.cookie_claimant = self.cookie
        self.cookie = None
        self.journey("cookie", self.page, self.front_door("claimant-of-page"), day=self.days[2],
                     phone="+15550170003")
        self.assertNotEqual(self.cookie, self.cookie_claimant, "each visitor gets its own cookie")

        result = subprocess.run([sys.executable, "-B", "-m", "actdesk.funnel", "--state-dir",
                                 self.settings.state_dir], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        counts = json.loads(result.stdout)
        # Each kind books and moves one customer (2 quotes, 2 approvals, 2 writes) and, as the claimant of another,
        # quotes a cancel the revoke stops, then a cancel that expires, gets the fresh quote, and approves it
        # (3 quotes, 1 approval, 1 write). The confirm a revoke stopped is not a funnel event.
        # Poppy and cookie creators are refused a move and a cancel (claim_required) before they claim their phone.
        expected = {"quoted": 5, "approved": 3, "booked": 3, "refused": 0, "expired": 1, "orphaned": 0}
        self.assertEqual(counts, {"front_door": expected, "poppy": {**expected, "refused": 2},
                                  "cookie": {**expected, "refused": 2}, "token": dict.fromkeys(expected, 0)})
        for private in ("example.test", "Guest", "+1555", "subject-e2e", self.cookie or "-"):
            self.assertNotIn(private, result.stdout)


if __name__ == "__main__":
    unittest.main()
