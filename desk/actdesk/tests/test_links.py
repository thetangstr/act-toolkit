"""Ending links. The customer signs out other assistants; the business revokes with actdesk.links."""

import hmac
import json
import os
import re
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from actdesk.journal import Journal
from actdesk.tests.test_guest import PHONE, session
from actdesk.tests.test_integration_06 import CookieTests


ROOT = Path(__file__).resolve().parents[2]
VIC = "+15550177"
LATER = "2030-03-13T10:15:00+00:00"
SIGN_OUT = "Set sign_out_others to true to unlink every other assistant or browser from this customer."


class LinkRevocationTests(CookieTests):
    def setUp(self):
        super().setUp()
        self.vic = self.system.create_customer({"name": "Vic", "email": "v@example.test", "phone": VIC})
        self.private = []  # every raw session, subject and keyed reference the tests make

    def sign_in(self, label):
        self.private.append(value := session(label))
        self.as_poppy(value)
        return value

    def claim_as(self, label, phone=PHONE, **extra):
        self.sign_in(label)
        self.now += 3600  # past the backoff between codes for one number
        self.assertEqual(self.tool("claim_start", {"phone": phone})["status"], "code_sent")
        return self.tool("claim_finish", {"phone": phone, "code": self.code_for(phone), **extra})

    def link_cookie(self, customer_id):
        """A browser's unverified link to this customer: only a quote that created it makes one, so write it here."""
        cookie = self.visitor()
        visitor = cookie.partition("=")[2].partition(".")[0]
        key = (self.state_dir / "guest.key").read_bytes()
        ref = "cookie:" + hmac.new(key, visitor.encode(), sha256).hexdigest()
        with Journal(self.state_dir).transaction() as db:
            db.execute("INSERT INTO guests VALUES (?, ?, 0)", (ref, json.dumps({"id": customer_id})))
        self.private += [cookie, visitor]
        return cookie

    def sees(self, who):
        """The booking references a Poppy session or a page cookie sees."""
        if who.startswith("act_guest="):
            bookings = self.page("my_bookings", cookie=who)[2]["bookings"]
        else:
            self.as_poppy(who)
            bookings = self.tool("my_bookings")["bookings"]
        return [booking["reference"] for booking in bookings]

    def stranger(self, name, arguments):
        self.sign_in("stranger")
        return self.tool(name, arguments)

    def refs(self):
        with Journal(self.state_dir).transaction() as db:
            return [row["ref"] for row in db.execute("SELECT ref FROM guests")]

    def revoked_events(self):
        with Journal(self.state_dir).transaction() as db:
            rows = [dict(row) for row in db.execute("SELECT customer, reference, detail_json FROM events "
                                                    "WHERE kind = 'links_revoked' ORDER BY id")]
        text = json.dumps(rows)
        self.assertIsNone(re.search(r"[0-9a-f]{64}", text), "links_revoked holds no reference or hash")
        for value in self.private:
            self.assertNotIn(value, text)
        return [{**row, "detail": json.loads(row.pop("detail_json"))} for row in rows]

    def links(self, *args):
        self.private += self.refs()
        result = subprocess.run([sys.executable, "-B", "-m", "actdesk.links", "--state-dir", str(self.state_dir), *args],
                                cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
                                capture_output=True, text=True, timeout=30)
        printed = result.stdout + result.stderr
        self.assertIsNone(re.search(r"[0-9a-f]{64}", printed), printed)
        for value in self.private:
            self.assertNotIn(value, printed)
        return result

    def three_others(self):
        """Two Poppy sessions verified to Phoebe and one browser linked to her unverified."""
        own = self.system.add_booking(self.slot, self.phoebe["id"])["reference"]
        others = [self.sign_in("first-assistant"), self.sign_in("second-assistant")]
        for label in ("first-assistant", "second-assistant"):
            self.assertEqual(self.claim_as(label)["status"], "claimed")
        others.append(self.link_cookie(self.phoebe["id"]))
        for other in others:
            self.assertEqual(self.sees(other), [own])
        return own, others

    def test_sign_out_others_unlinks_every_other_reference_and_reports_how_many(self):
        self.start_http()
        own, others = self.three_others()
        claimed = self.claim_as("third-assistant", sign_out_others=True)
        self.assertEqual((claimed["status"], claimed["signed_out_others"]), ("claimed", 3))
        stranger = self.stranger("status", {"reference": own})
        for other in others:
            with self.subTest(other=other[:12]):
                self.assertEqual(self.sees(other), [])
        for label in ("first-assistant", "second-assistant"):
            self.sign_in(label)
            self.assertEqual(self.tool("status", {"reference": own}), stranger)
        self.assertEqual(self.sees(session("third-assistant")), [own])
        self.assertEqual([(event["customer"], event["detail"]) for event in self.revoked_events()],
                         [(self.phoebe["id"], {"count": 3})])

    def test_without_sign_out_others_verified_links_stay_and_unverified_ones_drop(self):
        self.start_http()
        own, others = self.three_others()
        for label, extra in (("omitted", {}), ("false", {"sign_out_others": False})):
            with self.subTest(label):
                cookie = self.link_cookie(self.phoebe["id"]) if label == "false" else others[2]
                claimed = self.claim_as(label, **extra)
                self.assertEqual(claimed["status"], "claimed")
                self.assertNotIn("signed_out_others", claimed)
                self.assertEqual([self.sees(other) for other in others[:2]], [[own], [own]])
                self.assertEqual(self.sees(cookie), [])
        self.assertEqual(self.revoked_events(), [])

    def test_a_failed_claim_with_sign_out_others_removes_nothing(self):
        self.start_http()
        own, others = self.three_others()
        self.sign_in("third-assistant")
        self.now += 3600
        self.tool("claim_start", {"phone": PHONE})
        wrong = self.tool("claim_finish", {"phone": PHONE, "code": self.wrong(self.code_for(PHONE)),
                                           "sign_out_others": True})
        self.assertEqual((wrong["status"], wrong["reason"]), ("refused", "claim_invalid"))
        self.assertNotIn("signed_out_others", wrong)
        for other in others:
            self.assertEqual(self.sees(other), [own])
        self.assertEqual(self.sees(session("third-assistant")), [])
        self.assertEqual(self.revoked_events(), [])

    def test_claim_finish_schema_and_page_script_offer_sign_out_others(self):
        self.start_http()
        _, _, data = self.request("tools/list")
        listed = next(tool for tool in data["result"]["tools"] if tool["name"] == "claim_finish")
        self.assertEqual(listed["inputSchema"]["properties"]["sign_out_others"], {"type": "boolean"})
        self.assertNotIn("sign_out_others", listed["inputSchema"]["required"])
        self.assertTrue(listed["description"].endswith(" " + SIGN_OUT), listed["description"])
        self.assertIs(listed["annotations"]["destructiveHint"], True, "it can unlink other assistants")
        _, tools = self.webmcp_tools()
        paged = next(tool for tool in tools if tool["name"] == "claim_finish")
        self.assertEqual((paged["inputSchema"], paged["description"]), (listed["inputSchema"], listed["description"]))
        self.sign_in("typed")
        _, _, bad = self.request("tools/call", {"name": "claim_finish", "arguments": {
            "phone": PHONE, "code": "000000", "sign_out_others": "yes"}})
        self.assertEqual(bad["error"]["code"], -32602)

    def test_list_counts_links_per_customer_without_printing_references(self):
        self.start_http()
        self.private.append("door-subject")
        self.as_front_door("door-subject")
        self.assertEqual(self.claim()["status"], "claimed")
        self.three_others()  # the cookie links last: a claim drops unverified links
        self.sign_in("vic-assistant")
        self.now += 3600
        self.assertEqual(self.claim(VIC)["status"], "claimed")
        listed = self.links("list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(listed.stdout.splitlines(), [
            f"{self.phoebe['id']}\tlinks 4\tverified 3\tfront_door 1\tpoppy 2\tcookie 1",
            f"{self.vic['id']}\tlinks 1\tverified 1\tfront_door 0\tpoppy 1\tcookie 0",
        ])

    def test_revoke_customer_ends_every_link_to_them_and_nothing_else(self):
        self.start_http()
        own, others = self.three_others()
        vics = self.system.add_booking({**self.slot, "start": f"{self.day}T11:15:00+00:00"}, self.vic["id"])["reference"]
        self.assertEqual(self.claim_as("vic-assistant", VIC)["status"], "claimed")
        stranger = self.stranger("status", {"reference": own})
        revoked = self.links("revoke", "--customer", self.phoebe["id"])
        self.assertEqual(revoked.returncode, 0, revoked.stderr)
        self.assertEqual(revoked.stdout, "Revoked 3 links.\n")
        for other in others:
            self.assertEqual(self.sees(other), [])
        self.sign_in("first-assistant")
        self.assertEqual(self.tool("status", {"reference": own}), stranger)
        self.assertEqual(self.sees(session("vic-assistant")), [vics])
        self.assertEqual(self.links("list").stdout.splitlines(),
                         [f"{self.vic['id']}\tlinks 1\tverified 1\tfront_door 0\tpoppy 1\tcookie 0"])
        self.assertEqual(self.system.get(own)["reference"], own, "bookings stay in the booking system")
        self.assertEqual([(event["customer"], event["detail"]) for event in self.revoked_events()],
                         [(self.phoebe["id"], {"count": 3, "by": "operator"})])
        self.assertEqual(self.links("revoke", "--customer", self.vic["id"]).stdout, "Revoked 1 link.\n")

    def test_revoke_all_needs_yes(self):
        self.start_http()
        own, others = self.three_others()
        self.assertEqual(self.claim_as("vic-assistant", VIC)["status"], "claimed")
        dry = self.links("revoke", "--all")
        self.assertNotEqual(dry.returncode, 0)
        self.assertIn("4 links to 2 customers", dry.stdout + dry.stderr)
        self.assertIn("--yes", dry.stdout + dry.stderr)
        self.assertEqual(len(self.refs()), 4)
        self.assertEqual(self.revoked_events(), [])
        done = self.links("revoke", "--all", "--yes")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "Revoked 4 links.\n")
        self.assertEqual(self.refs(), [])
        self.assertEqual(self.links("list").stdout, "")
        self.assertEqual([event["detail"] for event in self.revoked_events()], [{"count": 4, "by": "operator"}])
        self.assertEqual(self.sees(session("first-assistant")), [])

    def test_a_quote_made_before_a_revoke_cannot_be_confirmed_after_it(self):
        self.start_http()
        own, _ = self.three_others()
        quotes = {}
        for label in ("first-assistant", "second-assistant"):
            self.sign_in(label)
            quotes[label] = self.tool("quote", {"service": "S1", "start": LATER})["approval_id"]
        self.assertEqual(self.claim_as("third-assistant", sign_out_others=True)["signed_out_others"], 3)
        self.sign_in("first-assistant")
        refused = self.tool("confirm", {"approval_id": quotes["first-assistant"], "answer": "yes"})
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "not_yours"))
        self.sign_in("second-assistant")
        self.assertEqual(self.claim_as("second-assistant", VIC)["status"], "claimed")  # re-linked, to someone else
        self.sign_in("third-assistant")
        third = self.tool("quote", {"service": "S1", "start": LATER})["approval_id"]
        self.assertEqual(self.links("revoke", "--customer", self.phoebe["id"]).returncode, 0)
        refused = self.tool("confirm", {"approval_id": third, "answer": "yes"})
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "not_yours"))
        self.sign_in("second-assistant")
        refused = self.tool("confirm", {"approval_id": quotes["second-assistant"], "answer": "yes"})
        self.assertEqual(refused["status"], "refused")
        self.assertEqual([booking["reference"] for booking in self.system.customer_bookings(self.phoebe["id"])], [own])

    def test_a_claim_started_before_a_revoke_cannot_finish_after_it(self):
        self.start_http()
        self.three_others()
        for revoke in ("operator", "customer"):
            with self.subTest(revoke):
                self.sign_in("first-assistant")
                self.now += 3600
                self.assertEqual(self.claim_as("first-assistant")["status"], "claimed")  # linked again
                self.now += 3600
                self.assertEqual(self.tool("claim_start", {"phone": VIC})["status"], "code_sent")
                code = self.code_for(VIC)
                if revoke == "operator":
                    self.assertEqual(self.links("revoke", "--customer", self.phoebe["id"]).returncode, 0)
                else:
                    self.assertEqual(self.claim_as("other-assistant", sign_out_others=True)["status"], "claimed")
                self.sign_in("first-assistant")
                late = self.tool("claim_finish", {"phone": VIC, "code": code})
                self.assertEqual((late["status"], late["reason"]), ("refused", "claim_invalid"))
                self.assertEqual(self.tool("my_bookings"), {"bookings": []})
        self.assertTrue(self.revoked_events())

    def test_a_code_waiting_for_a_revoked_customer_cannot_finish_after_it(self):
        """Even when the reference that asked for it was not linked yet."""
        self.start_http()
        self.three_others()
        for revoke in (("--customer", self.phoebe["id"]), ("--all", "--yes")):
            with self.subTest(revoke[0]):
                self.now += 3600
                codes = {}
                for label, phone in (("late-comer", PHONE), ("vic-assistant", VIC)):
                    self.sign_in(label)
                    self.assertEqual(self.tool("claim_start", {"phone": phone})["status"], "code_sent")
                    codes[label] = phone, self.code_for(phone)
                self.assertEqual(self.links("revoke", *revoke).returncode, 0)
                for label, (phone, code) in codes.items():
                    self.sign_in(label)
                    finished = self.tool("claim_finish", {"phone": phone, "code": code})
                    if label == "vic-assistant" and revoke[0] == "--customer":  # another customer's code stays
                        self.assertEqual(finished["status"], "claimed")
                    else:
                        self.assertEqual((finished["status"], finished["reason"]), ("refused", "claim_invalid"))
                        self.assertEqual(self.tool("my_bookings"), {"bookings": []})

    def test_list_and_the_dry_run_only_read_the_journal(self):
        self.start_http()
        self.three_others()
        refs = self.refs()
        self.refs = lambda: refs  # the helper reads references before each run; the journal is about to be locked
        with closing(sqlite3.connect(self.state_dir / "desk.sqlite3")) as busy:
            busy.execute("BEGIN IMMEDIATE")  # the desk is writing
            listed, dry = self.links("list"), self.links("revoke", "--all")
        self.assertEqual((listed.returncode, listed.stderr, len(listed.stdout.splitlines())), (0, "", 1))
        self.assertEqual((dry.returncode, dry.stdout),
                         (1, "Would revoke 3 links to 1 customer. Add --yes to revoke them.\n"))


def load_tests(loader, standard, pattern):
    # Run only this file's checks, not the imported cookie tests again.
    return unittest.TestSuite(LinkRevocationTests(name) for name in vars(LinkRevocationTests) if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
