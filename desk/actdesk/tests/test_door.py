"""The front door's signed, single-use assertion (ACT-Door-Assertion) in place of the raw header."""

import json
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path

from actdesk.funnel import funnel
from actdesk.identity import Guests
from actdesk.journal import Journal
from actdesk.settings import SettingsError, load_settings
from actdesk.tests.test_guest import BUSINESS, GuestFixture, assertion, b64, signed

# The vector the front door's tests also check (toolkit/front-door/test/desks.test.ts), so both sides sign the
# same bytes: HMAC-SHA256(secret, "act-door/v1\0" + payload part) over this payload, at iat 1767225600.
VECTOR_SECRET = "fixed-vector-desk-secret-0123456789"  # gitleaks:allow (a test vector, not a secret)
VECTOR_PAYLOAD = ('{"v":1,"aud":"fern","ref":"KG-UhAYNjWrK9cLXSmKJVLHQbO4xnusJV-yWdTqKfo8",'
                  '"iat":1767225600,"exp":1767225660,"jti":"AAECAwQFBgcICQoLDA0ODw"}')
VECTOR = ("eyJ2IjoxLCJhdWQiOiJmZXJuIiwicmVmIjoiS0ctVWhBWU5qV3JLOWNMWFNtS0pWTEhRYk80eG51c0pWLXlXZFRxS2ZvOCIsImlhdCI6"
          "MTc2NzIyNTYwMCwiZXhwIjoxNzY3MjI1NjYwLCJqdGkiOiJBQUVDQXdRRkJnY0lDUW9MREEwT0R3In0"
          ".A8K3mJxbz4Prm8H7f1YXD1v5voMOZ080WT8IeJ86ME8")


class DoorAssertionTests(GuestFixture):
    def setUp(self):
        super().setUp()
        self.settings = replace(self.settings, customers="create")

    def send(self, *assertions, extra=()):
        """Call my_bookings with these ACT-Door-Assertion headers; return (HTTP status, structured result)."""
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.putrequest("POST", "/mcp")
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "my_bookings", "arguments": {}}}).encode()
            for name, value in (("Content-Type", "application/json"), ("Content-Length", str(len(body))),
                                *(("ACT-Door-Assertion", value) for value in assertions), *extra):
                connection.putheader(name, value)
            connection.endheaders(body)
            response = connection.getresponse()
            data = json.loads(response.read() or "null")
        finally:
            connection.close()
        return response.status, data and data.get("result", {}).get("structuredContent")

    def booked_through_the_door(self, ref):
        self.as_front_door(ref)
        offer = self.tool("quote", {"service": "S1", "start": self.start, "name": "Dora", "email": "dora@example.test"})
        return self.tool("confirm", {"approval_id": offer["approval_id"], "answer": "yes"})["reference"]

    def journal_dump(self):
        with closing(sqlite3.connect(self.state_dir / "desk.sqlite3")) as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            return json.dumps([[list(row) for row in db.execute(f"SELECT * FROM {table}")] for table in tables])

    def test_a_valid_assertion_is_a_front_door_call_for_its_ref(self):
        self.start_http()
        ref = "pairwise-" + secrets.token_urlsafe(16)
        booked = self.booked_through_the_door(ref)
        status, result = self.send(assertion(self.secret, ref, now=self.now))
        self.assertEqual((status, [booking["reference"] for booking in result["bookings"]]), (200, [booked]))
        self.assertEqual(funnel(self.state_dir)["front_door"]["booked"], 1)
        guests = Guests(Journal(self.state_dir), self.system, enabled=True, secret=None, send=None,
                        clock=self.clock, business_name="", limits={})
        self.assertIn(guests.reference("front_door", ref), self.journal_dump())

    def test_the_shared_vector_verifies(self):
        self.assertEqual(signed(VECTOR_SECRET, b64(VECTOR_PAYLOAD.encode())), VECTOR)
        self.settings = replace(self.settings, identity={"kind": "guest", "front_door_business": "fern"},
                                front_door_secret=VECTOR_SECRET)
        self.now = 1767225610
        self.start_http()
        self.assertEqual(self.send(VECTOR), (200, {"bookings": []}))
        self.now = 1767225660
        self.start_http()
        self.assertEqual(self.send(VECTOR)[1]["reason"], "customer_ref_required")

    def test_assertions_that_fail_a_check_are_signed_out_never_front_door_or_an_error(self):
        self.start_http()
        ref = "pairwise-" + secrets.token_urlsafe(16)
        self.booked_through_the_door(ref)
        now, door = int(self.now), self.secret

        def payload(**changes):
            base = {"v": 1, "aud": BUSINESS, "ref": ref, "iat": now, "exp": now + 60, "jti": secrets.token_urlsafe(16)}
            return signed(door, b64(json.dumps({key: value for key, value in (base | changes).items()
                                                if value is not None}).encode()))

        good = assertion(door, ref, now=now)
        cases = {
            "bad signature": good[:-2] + ("AA" if not good.endswith("AA") else "BA"),
            "another secret": assertion("not-the-secret", ref, now=now),
            "wrong aud": assertion(door, ref, now=now, aud="another-business"),
            "expired": assertion(door, ref, now=now, iat=now - 60),
            "iat in the future": assertion(door, ref, now=now, iat=now + 31, exp=now + 91),
            "lifetime over 120 s": assertion(door, ref, now=now, iat=now - 61, exp=now + 60),
            "v 2": payload(v=2), "v true": payload(v=True), "iat a string": payload(iat=str(now)),
            "exp a float": payload(exp=now + 60.5), "jti short": payload(jti="A" * 21),
            "jti not base64url": payload(jti="+" * 22), "no jti": payload(jti=""),
            "no aud": payload(aud=None), "an extra key": payload(sub="someone"), "ref a number": payload(ref=7), "ref null": signed(door, b64(json.dumps(
                {"v": 1, "aud": BUSINESS, "ref": None, "iat": now, "exp": now + 60, "jti": "A" * 22}).encode())),
            "ref unusable": payload(ref="has space"), "ref a lone surrogate": payload(ref="\ud800x"),
            "ref not base64url": payload(ref="a.b"),
            "not JSON": signed(door, b64(b"not json")), "a JSON list": signed(door, b64(b"[1]")),
            "not UTF-8": signed(door, b64(b"\xff\xfe")), "deep JSON": signed(door, b64(b"[" * 10_000)),
            "padded": good.split(".")[0] + "=." + good.split(".")[1], "no dot": good.replace(".", ""),
            "bad base64": "!!!." + good.split(".")[1], "empty": "", "one char payload": signed(door, "A"),
        }
        for name, value in cases.items():
            with self.subTest(name):
                status, result = self.send(value)
                self.assertEqual((status, result.get("reason")), (200, "customer_ref_required"))
        with self.subTest("two headers"):
            self.assertEqual(self.send(assertion(door, ref, now=now), assertion(door, ref, now=now))[1]["reason"],
                             "customer_ref_required")

    def test_the_payload_is_strict_utf8_json_and_ref_must_be_base64url(self):
        guests = Guests(Journal(self.state_dir), self.system, enabled=True, secret=self.secret, send=None,
                        clock=self.clock, business_name="", limits={"front_door_business": BUSINESS})
        now = int(self.now)

        def raw(text, encode=str.encode):
            return signed(self.secret, b64(encode(text.replace("JTI", secrets.token_urlsafe(16)))))

        claims = f'"v":1,"iat":{now},"exp":{now + 60},"jti":"JTI"'
        for name, value in {
            "duplicate aud": raw(f'{{"aud":"other","aud":"{BUSINESS}",{claims}}}'),
            "duplicate ref": raw(f'{{"aud":"{BUSINESS}","ref":"a","ref":"b",{claims}}}'),
            "UTF-8 BOM": raw(f'\ufeff{{"aud":"{BUSINESS}",{claims}}}'),
            "UTF-16": raw(f'{{"aud":"{BUSINESS}",{claims}}}', lambda text: text.encode("utf-16")),
        }.items():
            with self.subTest(name):
                self.assertIsNone(guests.door([value]))
        for ref in ("a b", " padded", "a.b", "\ud800x", "é", "a" * 257):  # signed out, never another caller
            with self.subTest(ref=ref[:20]):
                self.assertEqual(guests.door([assertion(self.secret, ref, now=now)]), {"ref": None})
        self.assertEqual(guests.door([assertion(self.secret, "Ab_-9" * 51, now=now)]), {"ref": "Ab_-9" * 51})

    def test_a_replayed_jti_is_refused_even_after_a_restart_and_expired_ones_are_pruned(self):
        self.start_http()
        ref = "pairwise-" + secrets.token_urlsafe(16)
        self.booked_through_the_door(ref)
        jti = secrets.token_urlsafe(16)
        once = assertion(self.secret, ref, now=self.now, jti=jti)
        self.assertEqual(len(self.send(once)[1]["bookings"]), 1)
        self.assertEqual(self.send(once)[1]["reason"], "customer_ref_required")
        again = assertion(self.secret, ref, now=self.now, jti=jti)  # a new signature cannot reuse the jti either
        self.assertEqual(self.send(again)[1]["reason"], "customer_ref_required")
        self.start_http()
        self.assertEqual(self.send(once)[1]["reason"], "customer_ref_required")
        dump = self.journal_dump()
        self.assertNotIn(jti, dump)
        self.assertNotIn(once.split(".")[1], dump)
        with closing(sqlite3.connect(self.state_dir / "desk.sqlite3")) as db:
            self.assertGreater(kept := db.execute("SELECT COUNT(*) FROM door_jtis").fetchone()[0], 1)
        self.now += 61
        self.assertEqual(len(self.send(assertion(self.secret, ref, now=self.now))[1]["bookings"]), 1)
        with closing(sqlite3.connect(self.state_dir / "desk.sqlite3")) as db:  # only the purge deletes
            self.assertEqual(db.execute("SELECT COUNT(*) FROM door_jtis").fetchone()[0], kept + 1)
        self.start_http()
        with closing(sqlite3.connect(self.state_dir / "desk.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM door_jtis").fetchone()[0], 1)

    def test_the_old_secret_and_customer_ref_headers_are_not_front_door(self):
        self.start_http()
        ref = "pairwise-" + secrets.token_urlsafe(16)
        booked = self.booked_through_the_door(ref)
        old = (("Authorization", f"Bearer {self.secret}"), ("ACT-Customer-Ref", ref))
        status, result = self.send(extra=old)
        self.assertNotIn(booked, json.dumps(result))
        self.assertEqual(status, 401)  # the token path finds no such token
        for value in (assertion(self.secret, now=self.now), assertion("not-the-secret", ref, now=self.now)):
            status, result = self.send(value, extra=old)
            self.assertEqual((status, result.get("reason")), (200, "customer_ref_required"))


class DoorSettingsTests(unittest.TestCase):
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

    def test_a_front_door_secret_needs_the_business_it_serves(self):
        env = {"DESK_DOOR": secrets.token_urlsafe(24)}
        door = {"kind": "guest", "front_door_secret_env": "DESK_DOOR"}
        self.assertEqual(self.load({**door, "front_door_business": "fern"}, env).identity["front_door_business"], "fern")
        for business in (None, "", " ", 7, ["fern"], " fern", "fern ", "fern\n"):
            with self.subTest(business=business), self.assertRaisesRegex(SettingsError, "front_door_business"):
                self.load(door if business is None else {**door, "front_door_business": business}, env)


if __name__ == "__main__":
    unittest.main()
