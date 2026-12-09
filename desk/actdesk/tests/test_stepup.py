"""A Poppy or page-cookie reference changes or cancels only through a binding a claim verified."""

import json
from dataclasses import replace
from http.client import HTTPConnection
from unittest.mock import patch

from actdesk import server
from actdesk.funnel import funnel
from actdesk.journal import Journal
from actdesk.links import revoke
from actdesk.tests.test_guest import GuestFixture, session

SHOP = "https://shop.example"
STEP_UP = ("Before changing or cancelling a booking, confirm the customer's phone: "
           "call claim_start, then claim_finish with the code.")


class StepUpTests(GuestFixture):
    def setUp(self):
        super().setUp()
        self.settings = replace(self.settings, customers="create", allowed_origins=(SHOP,))

    def as_cookie(self):
        """Become a new page visitor: fetch a fresh cookie from the listed origin and send it from then on."""
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                               headers={"Content-Type": "application/json", "Origin": SHOP})
            response = connection.getresponse()
            response.read()
            cookie = response.getheader("Set-Cookie").split(";")[0]
        finally:
            connection.close()
        self.headers, self.poppy_user = {"Origin": SHOP, "Cookie": cookie}, None

    def become(self, kind, label):
        if kind == "poppy":
            self.as_poppy(session(label))
        elif kind == "cookie":
            self.as_cookie()
        elif kind == "front_door":
            self.as_front_door(label)
        else:
            self.as_token()

    @staticmethod
    def at(number, hour=10):
        return f"2030-03-{12 + number}T{hour}:15:00+00:00"

    def book_new(self, phone, start):
        """Book as a new guest of the current caller, creating the customer from these details."""
        quote = self.tool("quote", {"service": "S1", "start": start, "name": "New Guest", "phone": phone})
        booked = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
        self.assertEqual(booked["status"], "booked", booked)
        return booked["reference"]

    def change_or_cancel(self, kind, reference, number=0):
        moved = {"start": self.at(number, 11)} if kind == "change" else {}
        return self.tool("quote", {"kind": kind, "reference": reference, **moved})

    def assert_step_up(self, result):
        self.assertEqual((result.get("status"), result.get("reason"), result.get("message")),
                         ("refused", "claim_required", STEP_UP))
        self.assertNotIn("approval_id", result)

    def done(self, kind):
        return {"change": "changed", "cancel": "cancelled"}[kind]

    def test_poppy_and_cookie_guests_change_or_cancel_only_after_a_claim(self):
        """Tests 1 to 4 and 7: refused at quote with no booking-system call, booking needs no claim, then a claim."""
        self.start_http()
        for number, (caller, kind) in enumerate([(c, k) for c in ("poppy", "cookie") for k in ("cancel", "change")]):
            with self.subTest(caller=caller, kind=kind):
                phone = f"+1555020{number}"
                self.become(caller, f"stepup-{caller}-{kind}")
                reference = self.book_new(phone, self.at(number))  # test 7: booking needs no claim
                with patch.object(self.system, "get", wraps=self.system.get) as get:
                    self.assert_step_up(self.change_or_cancel(kind, reference, number))
                    self.assert_step_up(self.change_or_cancel(kind, "no-such-booking", number))
                self.assertEqual(get.call_count, 0, "the gate comes before any booking-system call")
                self.assertEqual(self.system.get(reference)["start"], self.at(number))
                self.assertEqual(self.claim(phone)["status"], "claimed")
                quote = self.change_or_cancel(kind, reference, number)
                result = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
                self.assertEqual(result["status"], self.done(kind), result)

    def test_front_door_and_token_callers_need_no_claim(self):
        """Test 5."""
        self.start_http()
        for number, (caller, kind) in enumerate([(c, k) for c in ("front_door", "token") for k in ("cancel", "change")]):
            with self.subTest(caller=caller, kind=kind):
                self.become(caller, f"stepup-{caller}-{kind}")
                if caller == "token":
                    reference = self.book_http(self.at(number))["reference"]
                else:
                    reference = self.book_new(f"+1555021{number}", self.at(number))
                quote = self.change_or_cancel(kind, reference, number)
                self.assertIn("approval_id", quote, quote)
                result = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
                self.assertEqual(result["status"], self.done(kind), result)

    def test_confirm_checks_again_after_the_binding_is_reset_or_removed(self):
        """Test 6. A refused confirm leaves the quote open, so it confirms once the binding is verified again."""
        self.start_http()
        for number, (change, kind) in enumerate([(c, k) for c in ("reset", "remove") for k in ("cancel", "change")]):
            with self.subTest(change=change, kind=kind):
                phone = f"+1555022{number}"
                self.become("poppy", f"stepup-{change}-{kind}")
                reference = self.book_new(phone, self.at(number))
                self.assertEqual(self.claim(phone)["status"], "claimed")
                quote = self.change_or_cancel(kind, reference, number)
                self.assertIn("approval_id", quote, quote)
                with Journal(self.state_dir).transaction() as db:
                    row = db.execute("SELECT * FROM guests WHERE verified AND json_extract(customer_json, '$.id') = ?",
                                     (self.system.get(reference)["customer"],)).fetchone()
                    if change == "reset":
                        db.execute("UPDATE guests SET verified = 0 WHERE ref = ?", (row["ref"],))
                    else:
                        db.execute("DELETE FROM guests WHERE ref = ?", (row["ref"],))
                with patch.object(self.system, "get", wraps=self.system.get) as get:
                    refused = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
                self.assertEqual(get.call_count, 0)
                self.assertEqual(refused["status"], "refused", refused)
                if change == "reset":
                    self.assert_step_up(refused)
                self.assertEqual(self.system.get(reference)["start"], self.at(number))
                with Journal(self.state_dir).transaction() as db:
                    self.assertEqual(db.execute("SELECT state FROM approvals WHERE id = ?",
                                                (quote["approval_id"],)).fetchone()[0], "open")
                    db.execute("INSERT INTO guests VALUES (?, ?, 1) ON CONFLICT(ref) DO UPDATE SET verified = 1",
                               (row["ref"], row["customer_json"]))
                result = self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})
                self.assertEqual(result["status"], self.done(kind), result)

    def test_a_reset_or_revoke_that_lands_during_a_confirm_stops_its_write(self):
        """The link is checked again inside confirm's write
        lock, in the transaction that takes the approval, so a reset or revoke after step_up, or one from another
        process while the desk reads the booking system, refuses the confirm and leaves the quote open."""
        cases = [(when, change) for when in ("after step_up", "mid-confirm") for change in ("reset", "remove", "revoke")]
        for number, (when, change) in enumerate(cases):
            with self.subTest(when=when, change=change):
                self.start_http()
                self.become("poppy", f"race-{number}")
                phone = f"+1555024{number}"
                reference = self.book_new(phone, self.at(number))
                self.assertEqual(self.claim(phone)["status"], "claimed")
                customer = self.system.get(reference)["customer"]
                approval = self.change_or_cancel("cancel", reference, number)["approval_id"]

                def race(*_):
                    with Journal(self.state_dir).transaction() as db:
                        ref, = db.execute("SELECT ref FROM guests WHERE json_extract(customer_json, '$.id') = ?",
                                          (customer,)).fetchone()
                        if change == "reset":
                            db.execute("UPDATE guests SET verified = 0 WHERE ref = ?", (ref,))
                        elif change == "remove":
                            db.execute("DELETE FROM guests WHERE ref = ?", (ref,))
                    if change == "revoke":
                        revoke(Journal(self.state_dir), customer)

                step_up, services = server._DeskHTTP.step_up, self.system.services
                with (patch.object(server._DeskHTTP, "step_up", lambda *args: step_up(*args) or race())
                      if when == "after step_up" else patch.object(self.system, "services", lambda: race() or services())):
                    result = self.tool("confirm", {"approval_id": approval, "answer": "yes"})
                self.assertEqual((result["status"], result.get("reason")),
                                 ("refused", "claim_required" if change == "reset" else "not_yours"), result)
                self.assertTrue(self.system.get(reference)["live"], "the booking stays")
                with Journal(self.state_dir).transaction() as db:
                    self.assertEqual(db.execute("SELECT state FROM approvals WHERE id = ?", (approval,)).fetchone()[0],
                                     "open")
                    self.assertIsNone(db.execute("SELECT 1 FROM writes WHERE approval_id = ?", (approval,)).fetchone())

    def test_unbound_references_keep_todays_answers(self):
        """A reference with no binding gets what it got before the gate, for change and cancel alike."""
        own = self.system.add_booking(self.slot, self.phoebe["id"])["reference"]
        self.start_http()
        for caller in ("poppy", "cookie"):
            for kind in ("cancel", "change"):
                with self.subTest(caller=caller, kind=kind):
                    self.become(caller, f"unbound-{caller}-{kind}")
                    self.assertEqual(self.change_or_cancel(kind, own)["reason"], "contact_required")
        self.settings = replace(self.settings, customers="existing_only")
        self.start_http()
        self.as_poppy(session("unbound-existing"))
        for kind in ("cancel", "change"):
            self.assertEqual(self.change_or_cancel(kind, own)["reason"], "customer_not_found")

    def test_the_funnel_counts_the_refusal_without_personal_data(self):
        self.start_http()
        for number, caller in enumerate(("poppy", "cookie")):
            self.become(caller, f"funnel-{caller}")
            reference = self.book_new(f"+1555023{number}", self.at(number))
            self.assert_step_up(self.change_or_cancel("cancel", reference))
        counts = funnel(self.state_dir)
        self.assertEqual((counts["poppy"]["refused"], counts["cookie"]["refused"]), (1, 1))
        with Journal(self.state_dir).transaction() as db:
            rows = db.execute("SELECT customer, detail_json FROM events WHERE kind = 'refused'").fetchall()
        self.assertEqual(sorted(json.loads(row["detail_json"])["caller"] for row in rows), ["cookie", "poppy"])
        for row in rows:
            self.assertEqual(json.loads(row["detail_json"])["reason"], "claim_required")
            self.assertRegex(row["customer"], r"^C\d+$", "only the booking system's customer ID")
