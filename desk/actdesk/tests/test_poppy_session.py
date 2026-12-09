"""The desk verifies signed Poppy 1.0 Session JWTs and never trusts a raw Poppy-Session header.

Each security test first shows a valid session signing in, so a desk that treats every real Session JWT as
signed out fails at that control. Rule numbers (R1 ...) number the specification's requirements tested here.
"""

import hmac
import json
import logging
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
from base64 import urlsafe_b64decode
from dataclasses import replace
from hashlib import sha256, sha384
from math import gcd
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from actdesk.funnel import funnel
from actdesk.poppy_session import PoppySessions
from actdesk.settings import SettingsError, load_settings
from actdesk.testing.poppy_agent import Key, PoppyAgent, b64, jws
from actdesk.tests.test_guest import GuestFixture

P = 2**256 - 2**224 + 2**192 + 2**96 - 1
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
OPENSSL = shutil.which("openssl")
logging.getLogger("actdesk.poppy_session").addHandler(logging.NullHandler())  # refusals are expected here


def openssl(*args, data=None, folder):
    return subprocess.run(["openssl", *args], input=data, cwd=folder, capture_output=True, check=True,
                          timeout=30).stdout


def raw_signature(der):
    """ECDSA DER (SEQUENCE of two INTEGERs) to the JWS form: r and s as 32 bytes each."""
    assert der[0] == 0x30
    at, numbers = 2, []
    for _ in range(2):
        assert der[at] == 0x02
        size = der[at + 1]
        numbers.append(int.from_bytes(der[at + 2:at + 2 + size], "big"))
        at += 2 + size
    return b"".join(number.to_bytes(32, "big") for number in numbers)


@unittest.skipUnless(OPENSSL, "openssl not installed")
class SignatureVectorTests(unittest.TestCase):
    """Known-answer vectors: signatures made by openssl, then tampered and edge-case variants."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp()
        openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", "ec.pem", folder=cls.folder)
        point = openssl("ec", "-in", "ec.pem", "-pubout", "-outform", "DER", folder=cls.folder)[-65:]
        assert point[0] == 4
        cls.x, cls.y = int.from_bytes(point[1:33], "big"), int.from_bytes(point[33:], "big")
        cls.message = b"poppy known answer"
        cls.signature = raw_signature(openssl("dgst", "-sha256", "-sign", "ec.pem", data=cls.message, folder=cls.folder))
        cls.n = 2**2048
        while cls.n >= 15 << 2044:  # leave room for s + n below 2**2048, for the s >= n vector
            openssl("genrsa", "-out", "rsa.pem", "2048", folder=cls.folder)
            cls.n = int(openssl("rsa", "-in", "rsa.pem", "-noout", "-modulus", folder=cls.folder).split(b"=")[1], 16)
        text = openssl("rsa", "-in", "rsa.pem", "-noout", "-text", folder=cls.folder).decode()
        private = text.split("privateExponent:")[1].split("prime1:")[0]
        cls.d = int("".join(private.split()).replace(":", ""), 16)  # for raw RSA signatures of crafted encodings
        cls.pss = openssl("dgst", "-sha384", "-sign", "rsa.pem", "-sigopt", "rsa_padding_mode:pss",
                          "-sigopt", "rsa_pss_saltlen:48", data=cls.message, folder=cls.folder)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder)

    def es256(self, signature, message=None, x=None, y=None):
        from actdesk.poppy_session import es256_verify
        return es256_verify(self.x if x is None else x, self.y if y is None else y,
                            self.message if message is None else message, signature)

    def test_es256_accepts_openssl_signatures_and_refuses_tampered_ones(self):
        self.assertTrue(self.es256(self.signature))
        self.assertFalse(self.es256(self.signature, message=self.message + b"!"))
        flipped = bytearray(self.signature)
        flipped[40] ^= 1
        self.assertFalse(self.es256(bytes(flipped)))
        other = Key()
        self.assertFalse(self.es256(self.signature, x=other.x, y=other.y))
        for size in (0, 63, 65, 72):
            self.assertFalse(self.es256(self.signature[:size].ljust(size, b"\0")))
        self.assertFalse(self.es256(self.signature[:32] + b"\0" + self.signature[32:]), "s with a leading zero byte")

    def test_es256_refuses_r_or_s_of_zero_or_n_and_points_off_the_curve(self):
        r, s = self.signature[:32], self.signature[32:]
        for bad in (0, N, N + 1):
            with self.subTest(value=bad):
                self.assertFalse(self.es256(bad.to_bytes(32, "big") + s))
                self.assertFalse(self.es256(r + bad.to_bytes(32, "big")))
        self.assertFalse(self.es256(self.signature, y=self.y + 1))
        self.assertFalse(self.es256(self.signature, x=self.x + P))  # same point mod p, out of range

    def test_es256_refuses_an_invalid_curve_forgery(self):
        """A point of order 3 on another curve with a = -3 lets anyone forge, unless the key must be on P-256."""
        x = 2
        while True:  # 3-division polynomial: 3x^4 + 6ax^2 + 12bx - a^2 = 0, solved for b
            b = (9 + 18 * x * x - 3 * x**4) * pow(12 * x, -1, P) % P
            square = (x**3 - 3 * x + b) % P
            y = pow(square, (P + 1) // 4, P)
            if y * y % P == square and y:
                break
            x += 1
        from actdesk.poppy_session import G, _times
        e = int.from_bytes(sha256(self.message).digest(), "big")
        for s in range(1, 100):  # u2 = r/s must be a multiple of 3, so u2 * Q is the point at infinity
            r = _times(e * pow(s, -1, N) % N, G)[0] % N
            if r * pow(s, -1, N) % N % 3 == 0:
                break
        forged = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        self.assertFalse(self.es256(forged, x=x, y=y))

    def test_es256_accepts_high_s_since_poppy_and_jwa_allow_it(self):
        """Neither Poppy 1.0 nor RFC 7518 forbids high s; the desk never keys anything on a signature."""
        high = self.signature[:32] + (N - int.from_bytes(self.signature[32:], "big")).to_bytes(32, "big")
        self.assertTrue(self.es256(high))

    def test_ps384_accepts_openssl_signatures_and_refuses_tampered_ones(self):
        from actdesk.poppy_session import ps384_verify
        self.assertTrue(ps384_verify(self.n, 65537, self.message, self.pss))
        self.assertFalse(ps384_verify(self.n, 65537, self.message + b"!", self.pss))
        flipped = bytearray(self.pss)
        flipped[100] ^= 1
        self.assertFalse(ps384_verify(self.n, 65537, self.message, bytes(flipped)))
        self.assertFalse(ps384_verify(self.n, 65537, self.message, self.pss[1:]))
        self.assertFalse(ps384_verify(self.n, 65537, self.message, self.n.to_bytes(256, "big")))
        self.assertFalse(ps384_verify(self.n, 65537, self.message, b"\0" + self.pss), "a leading zero byte")

    def raw_pss(self, trailer=0xBC, padding=0, separator=1, top=False, small=False):
        """Sign an EMSA-PSS encoding (RFC 8017 9.1.1) with raw RSA, breaking at most one of its rules.

        Tries salts until the encoding is below n and, if `small`, the signature plus n is below 2**2048."""
        for count in range(256):
            hashed, salt = sha384(self.message).digest(), bytes([count]) * 48
            digest = sha384(bytes(8) + hashed + salt).digest()
            block = bytearray(bytes(158) + bytes([separator]) + salt)
            block[7] = padding
            mask = b"".join(sha384(digest + i.to_bytes(4, "big")).digest() for i in range(5))[:207]
            masked = bytearray(a ^ b for a, b in zip(block, mask))
            masked[0] = masked[0] & 0x7F | (0x80 if top else 0)
            encoded = bytes(masked) + digest + bytes([trailer])
            signature = pow(int.from_bytes(encoded, "big"), self.d, self.n)
            if int.from_bytes(encoded, "big") < self.n and (not small or signature + self.n < 2**2048):
                return signature.to_bytes(256, "big")
        self.fail("no usable salt")

    def test_ps384_refuses_rsa_keys_whose_exponent_is_below_65537(self):
        """With e = 1 the signature is the encoding itself, so anyone can forge."""
        from actdesk.poppy_session import ps384_verify
        encoded = pow(int.from_bytes(self.raw_pss(), "big"), 65537, self.n)
        self.assertFalse(ps384_verify(self.n, 1, self.message, encoded.to_bytes(256, "big")), "e = 1")
        multiple = 65537 * self.d - 1  # a multiple of the key's lambda(n)
        small = next(e for e in range(3, 65537, 2) if gcd(e, multiple) == 1)
        forged = pow(encoded, pow(small, -1, multiple), self.n).to_bytes(256, "big")
        self.assertFalse(ps384_verify(self.n, small, self.message, forged), f"e = {small}")
        self.assertTrue(ps384_verify(self.n, 65537, self.message, self.raw_pss()), "control")

    def test_ps384_refuses_encodings_that_break_one_rule(self):
        from actdesk.poppy_session import ps384_verify
        self.assertTrue(ps384_verify(self.n, 65537, self.message, self.raw_pss()), "control")
        for name, options in (("trailer", {"trailer": 0xBD}), ("padding", {"padding": 1}),
                              ("separator", {"separator": 2}), ("leftmost bit", {"top": True})):
            with self.subTest(name):
                self.assertFalse(ps384_verify(self.n, 65537, self.message, self.raw_pss(**options)))
        s = int.from_bytes(self.raw_pss(small=True), "big")
        self.assertTrue(ps384_verify(self.n, 65537, self.message, s.to_bytes(256, "big")))
        self.assertFalse(ps384_verify(self.n, 65537, self.message, (s + self.n).to_bytes(256, "big")), "s + n")


class PoppyAgentSettingsTests(unittest.TestCase):
    def load(self, agents):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = {"business_name": "Test Studio", "zone": "Europe/Lisbon", "services_wording": {},
                  "rules_text": "Rules.", "payment_text": "Pay.", "notice_minutes": 0,
                  "identity": {"kind": "guest", "poppy_agents": agents}, "approval_routes": ["relayed_yes"],
                  "state_dir": "state", "listen": {"host": "127.0.0.1", "port": 0},
                  "adapter": {"module": "a:B", "settings": {}}}
        (directory / "desk.json").write_text(json.dumps(config), encoding="utf-8")
        return load_settings(str(directory / "desk.json"), {})

    def test_poppy_agents_lists_exact_https_client_ids_with_http_only_on_loopback(self):
        good = ["https://agent.example/agent.json", "https://agent.example:8443/a/b.json",
                "http://localhost:8080/agent.json", "http://127.0.0.1:9/agent.json", "http://[::1]:9/agent.json"]
        self.assertEqual(self.load(good).identity["poppy_agents"], good)
        self.assertEqual(self.load([]).identity["poppy_agents"], [])
        for bad in ("http://agent.example/agent.json", "https://agent.example", "https://agent.example/",
                    "https://AGENT.example/agent.json", "https://agent.example:443/agent.json",
                    "https://user" "@agent.example/agent.json", "https://agent.example/agent.json?x=1",
                    "https://agent.example/agent.json#x", "https://*.example/agent.json",
                    "https://agent.example/a/../agent.json", "https://agent.example/agent json", "ftp://a.example/x",
                    "agent.example/agent.json", 7, None):
            with self.subTest(agent=bad), self.assertRaisesRegex(SettingsError, "poppy_agents"):
                self.load([bad])
        with self.assertRaisesRegex(SettingsError, "poppy_agents"):
            self.load("https://agent.example/agent.json")


class SessionFixture(GuestFixture):
    def setUp(self):
        super().setUp()
        self.other, self.stranger = PoppyAgent(self.clock), PoppyAgent(self.clock)
        self.addCleanup(self.other.close)
        self.addCleanup(self.stranger.close)
        self.settings = replace(self.settings, customers="create", identity={
            "kind": "guest", "poppy_agents": [self.agent.client_id, self.other.client_id]})
        self.start_http()
        self.audience = f"http://127.0.0.1:{self.port}"

    def token(self, sub="usr_1", agent=None, **options):
        return (agent or self.agent).session(self.audience, sub, **options)

    def signed_in(self, token, **headers):
        """Whether the desk takes this call as a Poppy caller. A header given as None is left out.

        Keeps an HTTP 400 reply's body in `refusal`, or None when the reply was 200."""
        self.poppy_user = None
        self.headers = {k: v for k, v in {"Poppy-Session": token, "Poppy-Version": "1.0", **headers}.items()
                        if v is not None}
        status, _, data = self.request("tools/call", {"name": "my_bookings", "arguments": {}})
        self.refusal = data if status == 400 else None
        if status == 400:
            return False
        self.assertEqual(status, 200, data)
        return data["result"]["structuredContent"].get("reason") != "customer_ref_required"

    def assertRefused(self, token, error="invalid_session", **headers):
        """A token naming a listed agent that fails a check gets HTTP 400 and the spec's error (3.4, 5.3); with
        `error` None, the caller is signed out instead."""
        self.assertTrue(self.signed_in(self.token()), "control: a valid session signs in")
        self.assertFalse(self.signed_in(token, **headers))
        self.assertEqual(self.refusal, error and {"error": error})

    def book(self, sub="usr_1"):
        self.as_poppy(sub)  # the fixture signs a fresh Session JWT from self.agent for each request
        quote = self.tool("quote", {"service": "S1", "start": self.start, "name": "Sam", "email": "s@example.test"})
        return self.tool("confirm", {"approval_id": quote["approval_id"], "answer": "yes"})

    def bookings(self, token):
        self.poppy_user, self.headers = None, {"Poppy-Session": token, "Poppy-Version": "1.0"}
        return [booking["reference"] for booking in self.tool("my_bookings").get("bookings", [])]


def _part(token, index):
    part = token.split(".")[index]
    return urlsafe_b64decode(part + "=" * (-len(part) % 4))


class SessionTests(SessionFixture):
    # Identity and references -----------------------------------------------------------------------------------

    def test_a_signed_session_books_without_cookies_and_counts_as_poppy(self):
        """R15: the Session header alone, without cookies, is enough."""
        booked = self.book()
        self.assertEqual(booked["status"], "booked")
        self.assertEqual(self.bookings(self.token()), [booked["reference"]])
        self.assertEqual(funnel(self.state_dir)["poppy"]["booked"], 1)

    def test_the_same_agent_and_user_across_tokens_share_one_reference_and_its_bookings(self):
        """R7: a new delegated key and a new sid for the same user ID is the same customer."""
        booked = self.book("usr_same")["reference"]
        fresh = self.token("usr_same", key=Key())
        self.assertNotEqual(json.loads(_part(fresh, 0))["kid"], json.loads(_part(self.token("usr_same"), 0))["kid"])
        self.assertEqual(self.bookings(fresh), [booked])
        self.now += 7 * 3600  # the agent's delegation has rotated
        self.assertEqual(self.bookings(self.token("usr_same")), [booked])

    def test_two_agents_with_the_same_user_id_get_different_references(self):
        booked = self.book("usr_shared")["reference"]
        self.assertTrue(self.signed_in(self.token("usr_shared", agent=self.other)))
        self.assertEqual(self.bookings(self.token("usr_shared", agent=self.other)), [])
        self.assertEqual(self.bookings(self.token("usr_shared")), [booked])
        self.assertEqual(self.bookings(self.token("usr_other")), [])

    def test_the_journal_never_holds_the_session_jwt_or_its_claims(self):
        self.book("usr_private")
        token = self.token("usr_private")
        header, claims = (json.loads(_part(token, index)) for index in (0, 1))
        with sqlite3.connect(self.state_dir / "desk.sqlite3") as db:
            dump = json.dumps([[list(row) for row in db.execute(f"SELECT * FROM {table}")]
                               for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")])
        for secret in (token, token.split(".")[2], header["poppy_dlg"], claims["sid"], claims["jti"], "usr_private",
                       self.agent.client_id):
            self.assertNotIn(secret, dump)

    # Signatures and delegations (R3-R8) ------------------------------------------------------------------------

    def test_a_forged_token_is_refused(self):
        valid = self.token()
        header, claims, signature = valid.split(".")
        forged_claims = b64(json.dumps({**json.loads(_part(valid, 1)), "sub": "usr_victim"}).encode())
        mine, theirs = Key(), Key()
        for token in (
                f"{header}.{forged_claims}.{signature}",  # changed claims, old signature
                self.token(key=mine, header={"kid": theirs.thumbprint()}, delegation=self.agent.delegation(theirs)),
                self.token(delegation=self.agent.delegation(mine, sign=Key().sign), key=mine),  # root not in jwks
                self.token(key=mine, header={"kid": "not-the-thumbprint"}),
        ):
            with self.subTest(token=token[-12:]):
                self.assertRefused(token)

    def test_a_session_jwt_without_a_delegation_is_refused_even_if_signed_by_a_jwks_key(self):
        """R5."""
        root = self.agent.root
        direct = jws({"typ": "poppy-session+jwt", "alg": "ES256", "kid": "root"},
                     json.loads(_part(self.token(), 1)), root.sign)
        self.assertRefused(direct)
        self.assertRefused(self.token(key=root, header={"poppy_dlg": None}))

    def test_a_missing_expired_or_overlong_delegation_is_refused(self):
        """R6."""
        key, now = Key(), int(self.now)
        delegation = self.agent.delegation
        self.assertRefused(self.token(key=key, header={"poppy_dlg": None}))
        self.assertRefused(self.token(key=key, delegation=delegation(key, claims={"iat": now - 7200, "exp": now})))
        self.assertTrue(self.signed_in(self.token(key=key, delegation=delegation(key, claims={"exp": now + 1}))))
        self.assertRefused(self.token(key=key, delegation=delegation(key, claims={"exp": now + 86401})))
        self.assertTrue(self.signed_in(self.token(key=key, delegation=delegation(key, claims={"exp": now + 86400}))))
        self.assertRefused(self.token(key=key, delegation=delegation(key, claims={"iat": now + 11})))
        self.assertTrue(self.signed_in(self.token(key=key, delegation=delegation(key, claims={"iat": now + 10}))))
        for missing in ("iat", "exp", "jti", "cnf"):
            with self.subTest(missing=missing):
                self.assertRefused(self.token(key=key, delegation=delegation(key, claims={missing: None})))

    def test_a_delegation_whose_key_left_the_jwks_is_refused(self):
        """10.7: removing a key from jwks_uri revokes its delegations once the cache expires."""
        self.assertTrue(self.signed_in(self.token()))
        self.agent.jwks = {"keys": [Key().jwk(kid="root")]}
        self.assertTrue(self.signed_in(self.token()), "the key set is cached")
        self.now += 300
        self.assertFalse(self.signed_in(self.token()))

    def test_a_delegated_key_with_private_members_is_refused(self):
        """R8."""
        key = Key()
        cnf = {"jwk": key.jwk(d=b64(key.d.to_bytes(32, "big")))}
        self.assertRefused(self.token(key=key, delegation=self.agent.delegation(key, claims={"cnf": cnf})))

    def test_wrong_typ_or_alg_is_refused_including_none_and_hs256(self):
        """R1, R2, R4."""
        valid = self.token()
        header, claims, _ = valid.split(".")
        plain = json.loads(_part(valid, 0))
        secret = self.agent.root.jwk()["x"].encode()
        for name, changes in (("typ JWT", {"typ": "JWT"}), ("typ dlg", {"typ": "poppy-delegation+jwt"}),
                              ("typ case", {"typ": "Poppy-Session+JWT"}), ("no typ", {"typ": None}),
                              ("ES384", {"alg": "ES384"}), ("PS384", {"alg": "PS384"}), ("crit", {"crit": ["x"]})):
            with self.subTest(name):
                self.assertRefused(self.token(header=changes))
        for alg in ("none", "HS256"):
            head = b64(json.dumps({**plain, "alg": alg}).encode())
            mac = b"" if alg == "none" else hmac.new(secret, f"{head}.{claims}".encode(), sha256).digest()
            with self.subTest(alg):
                self.assertRefused(f"{head}.{claims}.{b64(mac)}")
        key = Key()
        for name, changes in (("dlg typ", {"typ": "poppy-session+jwt"}), ("dlg no typ", {"typ": None}),
                              ("dlg alg", {"alg": "ES384"}), ("dlg none", {"alg": "none"}),
                              ("dlg HS256", {"alg": "HS256"})):
            with self.subTest(name):
                self.assertRefused(self.token(key=key, delegation=self.agent.delegation(key, header=changes)))

    @unittest.skipUnless(OPENSSL, "openssl not installed")
    def test_delegations_signed_with_ps384_are_accepted(self):
        """R3: Companies MUST accept delegations signed with ES256 and with PS384."""
        folder = self.enterContext(tempfile.TemporaryDirectory())

        def root(bits):
            openssl("genrsa", "-out", f"{bits}.pem", str(bits), folder=folder)
            n = int(openssl("rsa", "-in", f"{bits}.pem", "-noout", "-modulus", folder=folder).split(b"=")[1], 16)
            self.agent.jwks["keys"].append({"kty": "RSA", "kid": f"rsa{bits}", "e": "AQAB",
                                            "n": b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))})
            return lambda data: openssl("dgst", "-sha384", "-sign", f"{bits}.pem", "-sigopt", "rsa_padding_mode:pss",
                                        "-sigopt", "rsa_pss_saltlen:48", data=data, folder=folder)

        sign = root(2048)
        small = root(1024)
        key = Key()
        signed = self.agent.delegation(key, header={"alg": "PS384", "kid": "rsa2048"}, sign=sign)
        self.assertTrue(self.signed_in(self.token(key=key, delegation=signed)))
        head, claims, signature = signed.split(".")
        self.assertRefused(self.token(key=key, delegation=f"{head}.{claims}.{signature[:-4]}AAAA"))
        self.assertRefused(self.token(key=key, delegation=self.agent.delegation(
            key, header={"alg": "PS384", "kid": "rsa1024"}, sign=small)))
        self.assertRefused(self.token(key=key, delegation=self.agent.delegation(
            key, header={"alg": "ES256", "kid": "rsa2048"}, sign=key.sign)))

    # Claims (R9-R13) -------------------------------------------------------------------------------------------

    def test_wrong_audience_is_refused(self):
        for aud in ("http://127.0.0.1:1", f"{self.audience}/", f"{self.audience}/mcp", [self.audience],
                    self.audience.upper(), None):
            with self.subTest(aud=aud):
                self.assertRefused(self.token(claims={"aud": aud}))

    def test_an_expired_or_future_token_is_refused_60_seconds_back_or_10_ahead(self):
        """With "iat now+60", a copied token works for at most 70 s."""
        now = int(self.now)
        for iat in (now - 60, now + 10):
            self.assertTrue(self.signed_in(self.token(claims={"iat": iat})), iat - now)
        for iat in (now - 61, now + 11, now + 60, now - 86400, str(now), None):
            with self.subTest(iat=iat):
                self.assertRefused(self.token(claims={"iat": iat}))
        token = self.token()
        self.assertTrue(self.signed_in(token))
        self.now += 61
        self.assertFalse(self.signed_in(token), "a copied token works only briefly")

    def test_the_method_and_url_must_match_the_request(self):
        for claims in ({"htm": "GET"}, {"htm": "post"}, {"htu": f"{self.audience}/other"},
                       {"htu": f"{self.audience}/mcp?x=1"}, {"htu": "http://127.0.0.1:1/mcp"}, {"htm": None},
                       {"htu": None}):
            with self.subTest(claims=claims):
                self.assertRefused(self.token(claims=claims))

    def test_every_required_claim_must_be_present_and_well_formed(self):
        for claim in ("iss", "aud", "sid", "sub", "htm", "htu", "iat", "jti"):
            with self.subTest(missing=claim):  # without iss, the token names no listed agent: signed out
                self.assertRefused(self.token(claims={claim: None}), None if claim == "iss" else "invalid_session")
        for claims in ({"sid": "has space"}, {"sid": "x" * 257}, {"sid": ""}, {"sub": ""}, {"sub": 7},
                       {"sub": "x" * 257}, {"jti": ""}):
            with self.subTest(claims=claims):
                self.assertRefused(self.token(claims=claims))

    def test_ath_without_an_access_token_is_refused(self):
        """R12: without an access token, ath MUST be absent."""
        self.assertRefused(self.token(claims={"ath": b64(sha256(b"token").digest())}))

    def test_a_session_with_an_authorization_header_is_not_a_poppy_caller(self):
        """The desk issues Personal Agents no access tokens, so it can't check the token was issued to iss (5.3)."""
        booked = self.book()["reference"]
        self.assertEqual(self.bookings(self.token()), [booked])
        self.headers["Authorization"] = "Bearer " + self.identity_value  # a valid bearer-file token
        self.headers["Poppy-Session"] = self.token()
        self.assertNotIn(booked, [booking["reference"] for booking in self.tool("my_bookings")["bookings"]])

    def test_poppy_version_must_be_present_and_compatible(self):
        """R14 (3.4)."""
        self.assertTrue(self.signed_in(self.token(), **{"Poppy-Version": "1.1"}))
        for version in (None, "2.0", "0.4", "1", "1.0.0", "v1.0"):
            with self.subTest(version=version):
                self.assertRefused(self.token(), "version_unsupported", **{"Poppy-Version": version})

    def test_audience_and_url_come_from_public_url_and_the_desk_has_no_issuer(self):
        """R9, R10: the identifier is https://{organization.domain} without an issuer (3.2), so the protected
        resource metadata answers 404. aud and htu come from public_url, never from the Host header."""
        self.settings = replace(self.settings, public_url="http://LOCALHOST:9")
        self.start_http()
        self.assertTrue(self.signed_in(self.agent.session("http://localhost:9", "usr_1")))
        self.assertFalse(self.signed_in(self.agent.session(f"http://127.0.0.1:{self.port}", "usr_1")))
        replies = {}
        for path in ("/.well-known/poppy.json", "/.well-known/oauth-protected-resource"):
            connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
            try:
                connection.request("GET", path)
                response = connection.getresponse()
                replies[path] = response.status, response.read()
            finally:
                connection.close()
        self.assertEqual(replies["/.well-known/oauth-protected-resource"][0], 404)
        self.assertEqual(json.loads(replies["/.well-known/poppy.json"][1])["organization"]["domain"], "localhost:9")

    def test_only_canonical_base64url_is_accepted(self):
        """Unused low bits in the last character would give one signature several encodings."""
        valid = self.token()
        last = valid[-1]
        same = next(char for char in "AEIMQUYcgkosw048" if char != last and
                    _part(valid[:-1] + char, 2) == _part(valid, 2))
        self.assertRefused(valid[:-1] + same)

    def test_a_session_jwt_in_the_url_is_not_accepted(self):
        """R22 (5.6): Companies MUST NOT accept tokens or Session JWTs from a URL."""
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        try:
            connection.request("POST", f"/mcp?poppy_session={self.token()}", "{}",
                               headers={"Content-Type": "application/json", "Poppy-Version": "1.0"})
            self.assertEqual(connection.getresponse().status, 404)
        finally:
            connection.close()

    def test_raw_and_malformed_session_headers_are_refused_and_never_a_500(self):
        """R13, R25: an unverified header is never used. One naming a listed agent gets invalid_session; one that
        names none is ignored, and the caller is signed out."""
        valid = self.token()
        head, claims, signature = valid.split(".")
        unnamed = ["1", "a" * 22, "Az09_-" * 4, "a" * 256, "a.b.c", "..", "x" * 9000,
                   self.token(claims={"iss": [self.agent.client_id]})]
        named = [f"{head}.{claims}", f"{valid}.x", f"{head}={'.'}{claims}.{signature}",
                 f"{b64(b'[]')}.{claims}.{signature}", f"{b64(b'not json')}.{claims}.{signature}", valid + "A",
                 self.token(header={"kid": {"a": 1}}), self.token(header={"poppy_dlg": 5}),
                 self.token(claims={"iat": 10**400}),
                 self.token(claims={"iat": float("nan")}), self.token(claims={"iat": 1e300})]
        for tokens, error in ((unnamed, None), (named, "invalid_session")):
            for token in tokens:
                with self.subTest(token=token[:30]):
                    self.assertRefused(token, error)

    # Agents and their keys (R16-R21) ---------------------------------------------------------------------------

    def test_an_agent_that_is_not_listed_is_refused_and_never_fetched(self):
        self.assertRefused(self.token(agent=self.stranger), None)
        self.assertEqual(self.stranger.fetched, [])

    def test_an_empty_or_absent_agent_list_accepts_no_poppy_sessions(self):
        for identity in ({"kind": "guest", "poppy_agents": []}, {"kind": "guest"}):
            with self.subTest(identity=identity):
                self.agent.fetched.clear()
                self.settings = replace(self.settings, identity=identity)
                self.start_http(listed=False)
                self.audience = f"http://127.0.0.1:{self.port}"
                self.assertFalse(self.signed_in(self.token()))
                self.assertEqual(self.agent.fetched, [])

    def test_a_root_key_must_suit_its_algorithm(self):
        """A key set entry signs a delegation only as the key type, curve, alg and use it declares."""
        root = self.agent.root.jwk(kid="root")
        for name, changes in (("P-384", {"crv": "P-384"}), ("OKP", {"kty": "OKP"}), ("alg", {"alg": "PS384"}),
                              ("use", {"use": "enc"})):
            with self.subTest(name):
                self.agent.jwks = {"keys": [{**root, **changes}]}
                self.start_http(listed=False)
                self.audience = f"http://127.0.0.1:{self.port}"
                self.assertFalse(self.signed_in(self.token()))
        self.agent.jwks = {"keys": [{**root, "alg": "ES256", "use": "sig"}]}
        self.start_http(listed=False)
        self.audience = f"http://127.0.0.1:{self.port}"
        self.assertTrue(self.signed_in(self.token()))

    def test_a_delegation_names_the_same_client_id_as_its_session(self):
        """Two client_ids that share a key set are still two agents (5.3, Operator signatures)."""
        second = f"{self.agent.origin}/second.json"
        self.agent.replies["/second.json"] = (200, {}, json.dumps({**self.agent.metadata, "client_id": second}).encode())
        self.settings = replace(self.settings, identity={"kind": "guest", "poppy_agents": [self.agent.client_id, second]})
        self.start_http()
        self.audience = f"http://127.0.0.1:{self.port}"
        key = Key()
        as_second = {"iss": second}
        self.assertTrue(self.signed_in(self.token(key=key, claims=as_second,
                                                  delegation=self.agent.delegation(key, claims=as_second))))
        self.assertRefused(self.token(key=key, claims=as_second))  # its delegation names the first client_id

    def test_a_token_from_agent_a_cannot_pass_as_agent_b(self):
        a, b = self.agent, self.other
        self.assertTrue(self.signed_in(self.token(agent=b)))
        key = Key()
        as_b = {"iss": b.client_id}
        self.assertRefused(self.token(agent=a, claims=as_b))  # A's delegation names A
        # A's root signs a delegation naming B; B's key set also has a "root", so only the signature tells them apart.
        self.assertRefused(self.token(agent=a, key=key, claims=as_b, delegation=a.delegation(key, claims=as_b)))

    def test_key_urls_that_point_away_from_the_listed_agent_are_refused_and_never_fetched(self):
        """R17-R19: keys come only from the listed client_id's own metadata, on its own origin."""
        stranger_key = Key()
        embedded = {"jku": f"{self.stranger.origin}/jwks.json", "x5u": f"{self.stranger.origin}/cert",
                    "jwk": stranger_key.jwk()}
        self.assertRefused(self.token(key=stranger_key, header=embedded,
                                      delegation=self.agent.delegation(stranger_key, header=embedded,
                                                                       sign=self.stranger.root.sign)))
        self.assertEqual(self.stranger.fetched, [])
        for jwks_uri in (f"{self.stranger.origin}/jwks.json", self.stranger.origin.replace("http:", "https:") +
                         "/jwks.json", f"http://localhost:{self.agent.server.server_port}/jwks.json"):
            with self.subTest(jwks_uri=jwks_uri):
                self.restart_with_metadata(jwks_uri=jwks_uri)
                self.assertFalse(self.signed_in(self.token()))
        self.assertEqual(self.stranger.fetched, [])

    def restart_with_metadata(self, **changes):
        self.agent.metadata = {**self.agent.metadata, **changes}
        self.start_http(listed=False)
        self.audience = f"http://127.0.0.1:{self.port}"

    def test_client_metadata_must_name_the_url_it_was_fetched_from(self):
        """R16 (4.1): client_id MUST equal the URL the document was fetched from."""
        self.assertTrue(self.signed_in(self.token()))
        for client_id in (self.other.client_id, self.agent.client_id + "/", None):
            with self.subTest(client_id=client_id):
                self.restart_with_metadata(client_id=client_id)
                self.assertFalse(self.signed_in(self.token()))

    def test_redirects_are_never_followed(self):
        """R18 (5.3): fetch the client metadata without following redirects."""
        moved = (302, {"Location": f"{self.stranger.origin}/agent.json"}, b"")
        self.stranger.metadata["client_id"] = self.agent.client_id
        for path in ("/agent.json", "/jwks.json"):
            with self.subTest(path=path):
                self.agent.replies = {path: moved}
                self.start_http(listed=False)
                self.audience = f"http://127.0.0.1:{self.port}"
                self.assertFalse(self.signed_in(self.token()))
        self.assertEqual(self.stranger.fetched, [])

    def test_an_oversized_metadata_or_key_set_reply_is_refused(self):
        for path, document in (("/agent.json", self.agent.metadata), ("/jwks.json", self.agent.jwks)):
            for size, accepted in ((65536, True), (65537, False)):
                padded = json.dumps({**document, "pad": ""})
                body = json.dumps({**document, "pad": "x" * (size - len(padded))}).encode()
                self.assertEqual(len(body), size)
                with self.subTest(path=path, size=size):
                    self.agent.replies = {path: (200, {"Content-Type": "application/json"}, body)}
                    self.start_http(listed=False)
                    self.audience = f"http://127.0.0.1:{self.port}"
                    self.assertEqual(self.signed_in(self.token()), accepted)

    def test_a_slow_agent_times_out(self):
        def slow():
            time.sleep(0.6)
            return 200, {}, json.dumps(self.agent.metadata).encode()

        self.agent.replies = {"/agent.json": slow}
        with patch("actdesk.poppy_session.TIMEOUT", 0.2):
            self.start_http(listed=False)
            self.audience = f"http://127.0.0.1:{self.port}"
            self.assertFalse(self.signed_in(self.token()))

    # Caching (R20, R21) ----------------------------------------------------------------------------------------

    def fetches_after(self, seconds):
        """Sign in now, then again `seconds` later; return how many fetches the second sign-in made."""
        self.assertTrue(self.signed_in(self.token()))
        self.now += seconds
        before = len(self.agent.fetched)
        self.assertTrue(self.signed_in(self.token()))
        return len(self.agent.fetched) - before

    def fresh_desk(self, cache_control):
        self.agent.cache_control = cache_control
        self.start_http(listed=False)
        self.audience = f"http://127.0.0.1:{self.port}"

    def test_keys_are_cached_by_max_age_up_to_an_hour_with_a_five_minute_default(self):
        for cache_control, age in (("max-age=120", 120), ("public, max-age=900", 900), (None, 300),
                                   ("no-cache", 300), ("max-age=86400", 3600), ("max-age=0", 60)):
            with self.subTest(cache_control=cache_control):
                self.fresh_desk(cache_control)
                if cache_control is None:
                    self.agent.replies = {path: (200, {}, json.dumps(document).encode()) for path, document in
                                          (("/agent.json", self.agent.metadata), ("/jwks.json", self.agent.jwks))}
                self.assertEqual(self.fetches_after(age - 1), 0)
                self.assertEqual(self.fetches_after(1), 2)
                self.agent.replies = {}

    def test_an_unknown_key_id_refetches_at_most_once_a_minute(self):
        self.assertTrue(self.signed_in(self.token()))
        rotated = Key()
        self.agent.jwks = {"keys": [self.agent.root.jwk(kid="root"), rotated.jwk(kid="root-2")]}
        key = Key()
        new = self.agent.delegation(key, header={"kid": "root-2"}, sign=rotated.sign)
        self.now += 60
        before = len(self.agent.fetched)
        self.assertTrue(self.signed_in(self.token(key=key, delegation=new)), "an unknown kid triggers a refetch")
        self.assertEqual(len(self.agent.fetched) - before, 2)
        made_up = self.agent.delegation(key, header={"kid": "made-up"})
        for _ in range(3):
            self.assertFalse(self.signed_in(self.token(key=key, delegation=made_up)))
        self.now += 59
        self.assertFalse(self.signed_in(self.token(key=key, delegation=made_up)))
        self.assertEqual(len(self.agent.fetched) - before, 2)
        self.now += 1
        self.assertFalse(self.signed_in(self.token(key=key, delegation=made_up)))
        self.assertEqual(len(self.agent.fetched) - before, 4)

    def test_a_failed_fetch_is_not_retried_for_a_minute(self):
        self.agent.replies = {"/agent.json": (500, {}, b"")}
        self.start_http(listed=False)
        self.audience = f"http://127.0.0.1:{self.port}"
        self.assertFalse(self.signed_in(self.token()))
        self.agent.replies = {}
        self.now += 59
        self.assertFalse(self.signed_in(self.token()))
        self.assertEqual(self.agent.fetched, ["/agent.json"])
        self.now += 1
        self.assertTrue(self.signed_in(self.token()))


    def test_a_failed_refetch_keeps_keys_until_they_expire(self):
        """An unknown kid during an agent's outage doesn't sign its users out."""
        self.assertTrue(self.signed_in(self.token()))  # keys cached for 300 s
        self.now += 61
        self.agent.replies = {"/agent.json": (503, {}, b"")}
        key = Key()
        self.assertRefused(self.token(key=key, delegation=self.agent.delegation(key, header={"kid": "made-up"})))
        self.agent.replies = {}
        self.assertTrue(self.signed_in(self.token()), "the cached keys still had 239 s")
        self.now += 238
        self.agent.jwks = {"keys": [Key().jwk(kid="root")]}
        self.assertTrue(self.signed_in(self.token()))
        self.now += 1
        self.assertFalse(self.signed_in(self.token()), "expired keys are fetched again")

    # Delegations, errors and fetches ------------------------------------------------------------------------------------

    def test_a_delegated_key_signs_for_one_user_id_while_its_delegations_last(self):
        """Specification 5.2, paraphrased: a company may refuse, as invalid_session, a Session JWT from a
        delegated key that already signed for another user ID while one of that key's delegations lasts."""
        key, now = Key(), int(self.now)
        first = self.agent.delegation(key, claims={"exp": now + 600})
        self.assertTrue(self.signed_in(self.token("usr_alice", key=key, delegation=first)))
        self.assertRefused(self.token("usr_bob", key=key, delegation=first))
        second = self.agent.delegation(key, claims={"exp": now + 1200})
        self.assertRefused(self.token("usr_bob", key=key, delegation=second))
        self.assertTrue(self.signed_in(self.token("usr_alice", key=key, delegation=second)))
        self.assertTrue(self.signed_in(self.token("usr_alice", key=key, delegation=first)))
        self.assertEqual(self.bookings(self.token("usr_bob")), [])
        self.now += 600
        self.assertRefused(self.token("usr_bob", key=key, delegation=self.agent.delegation(key)))  # second lasts
        self.now += 600
        self.assertTrue(self.signed_in(self.token("usr_bob", key=key, delegation=self.agent.delegation(key))),
                        "once its delegations have ended, the key may serve another user")

    def test_a_listed_agents_failed_session_gets_400_and_one_log_line_without_the_token(self):
        """Specification 5.3 and 7, paraphrased: a failed Session check answers HTTP 400, error invalid_session."""
        valid = self.token("usr_logged")
        header, claims, signature = valid.split(".")
        sent = json.loads(_part(valid, 1))
        forged = f"{header}.{b64(json.dumps({**sent, 'sub': 'usr_victim'}).encode())}.{signature}"
        with self.assertLogs("actdesk.poppy_session", "WARNING") as logs:
            self.assertRefused(forged)
        self.assertEqual(len(logs.output), 1, logs.output)
        self.assertIn(self.agent.client_id, logs.output[0])
        self.assertIn("signature", logs.output[0])
        for secret in (forged, header, claims, signature, "usr_logged", "usr_victim", sent["sid"], sent["jti"]):
            self.assertNotIn(secret, logs.output[0])

    def test_logs_hold_no_agent_text_and_repeat_at_most_once_a_minute_per_reason(self):
        """A failed fetch logs the error's class name only, never text from the
        agent's server, and a refusal logs at most once a minute per agent and reason."""
        hostile = "HTTP Error 500: x\rWARNING:root:forged line \x1b[2J"
        with patch.object(PoppySessions, "_fetch_keys", side_effect=ValueError(hostile)), \
                self.assertLogs("actdesk.poppy_session", "WARNING") as logs:
            self.assertFalse(self.signed_in(self.token()))
        self.assertTrue(any("Could not fetch" in line and line.endswith("ValueError") for line in logs.output),
                        logs.output)
        self.assertFalse([line for line in logs.output if "forged" in line or "\x1b" in line or "\r" in line])

        def forged():
            header, _, signature = (valid := self.token("usr_logged")).split(".")
            return f"{header}.{b64(json.dumps({**json.loads(_part(valid, 1)), 'sub': 'usr_victim'}).encode())}.{signature}"

        self.now += 61  # past the fetch failure, so the keys are fetched again
        with self.assertLogs("actdesk.poppy_session", "WARNING") as logs:
            for _ in range(3):
                self.assertRefused(forged())
            self.assertRefused(self.token(), "version_unsupported", **{"Poppy-Version": "2.0"})
            self.now += 59
            self.assertRefused(forged())
            self.now += 1
            self.assertRefused(forged())
        self.assertEqual([line.rpartition(": ")[2] for line in logs.output],
                         ["the signature doesn't verify", "Poppy-Version is missing or not 1.x",
                          "the signature doesn't verify"])

    def test_a_session_naming_no_listed_agent_is_ignored_so_the_desk_still_answers(self):
        """An unlisted agent, a header the desk can't read, or a desk listing no agents: signed out."""
        for token in (self.token(agent=self.stranger), "1", "a.b.c"):
            with self.subTest(token=token[:20]):
                self.assertRefused(token, None)
                self.assertIn("services", self.tool("offerings"))
        self.settings = replace(self.settings, identity={"kind": "guest"})
        self.start_http(listed=False)
        self.audience = f"http://127.0.0.1:{self.port}"
        self.assertFalse(self.signed_in(self.token()))
        self.assertIsNone(self.refusal)
        self.assertIn("services", self.tool("offerings"))


def dripping(test, phase, accepted):
    """An agent address whose replies trickle in, a byte every 0.4 s for 4.8 s, in their headers or body."""
    listener = socket.create_server(("127.0.0.1", 0))
    test.addCleanup(listener.close)

    def drip(connection):
        with connection:
            connection.recv(4096)
            rest = b"Content-Length: 99\r\n\r\n" if phase == "body" else b"X-Slow: "
            connection.sendall(b"HTTP/1.1 200 OK\r\n" + rest)
            for _ in range(12):
                time.sleep(0.4)
                connection.sendall(b" ")

    def serve():
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            accepted.append(phase)
            Thread(target=drip, args=(connection,), daemon=True).start()

    Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{listener.getsockname()[1]}/agent.json"


class FetchDeadlineTests(unittest.TestCase):
    def test_a_dripping_agent_gets_3_seconds_in_all_and_never_delays_another_agent(self):
        """No lock shared across agents is held during a fetch, and a fetch has one deadline,
        headers included, not one per read. A fetch still running past it blocks only that agent's next fetch."""
        from actdesk.poppy_session import PoppySessions
        now, audience = [time.time()], "http://127.0.0.1:9"
        good = PoppyAgent(lambda: now[0])
        self.addCleanup(good.close)

        def attempt(sessions, token):
            started = time.monotonic()
            try:
                result = sessions.user(token, "POST", ["1.0"])
            except Exception as error:
                result = getattr(error, "error", error)
            return result, time.monotonic() - started

        for phase in ("headers", "body"):
            with self.subTest(phase=phase), patch("actdesk.poppy_session.TIMEOUT", 1):
                accepted = []
                slow = dripping(self, phase, accepted)
                sessions = PoppySessions([good.client_id, slow], audience, lambda: now[0])
                self.assertEqual(attempt(sessions, good.session(audience, "usr_1"))[0], (good.client_id, "usr_1"))
                key = Key()
                forge = lambda: jws(  # noqa: E731
                    {"typ": "poppy-session+jwt", "alg": "ES256", "kid": key.thumbprint(), "poppy_dlg": jws(
                        {"typ": "poppy-delegation+jwt", "alg": "ES256", "kid": "any"}, {"iss": slow}, key.sign)},
                    {"iss": slow, "aud": audience, "sid": "s", "sub": "u", "htm": "POST", "htu": f"{audience}/mcp",
                     "iat": int(now[0]), "jti": "j"}, key.sign)
                outcome = []
                attacker = Thread(target=lambda: outcome.append(attempt(sessions, forge())))
                attacker.start()
                time.sleep(0.3)
                healthy = attempt(sessions, good.session(audience, "usr_1"))
                attacker.join(6)
                self.assertEqual(healthy[0], (good.client_id, "usr_1"))
                self.assertLess(healthy[1], 0.5, "the healthy agent's cached keys")
                self.assertEqual(outcome[0][0], "invalid_session")
                self.assertLess(outcome[0][1], 1.6, "one deadline for the whole fetch")
                now[0] += 60
                again = attempt(sessions, forge())
                self.assertEqual(again[0], "invalid_session")
                self.assertLess(again[1], 0.5, "the stuck fetch is not started again")
                self.assertEqual(accepted, [phase])

if __name__ == "__main__":
    unittest.main()
