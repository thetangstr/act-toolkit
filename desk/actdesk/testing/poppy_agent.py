"""A Poppy 1.0 Personal Agent on loopback, for tests only.

It serves its client metadata and key set, and signs delegations and Session JWTs as
personalagentprotocol.org/docs/1.0/spec sections 4.1 and 5.2 describe. Its P-256 signer is kept apart from the
desk's verifier, so a bug they shared could not cancel out.
"""

import json
import secrets
import time
from base64 import urlsafe_b64encode
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

P = 2**256 - 2**224 + 2**192 + 2**96 - 1
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _add(p, q):
    if p is None or q is None:
        return p or q
    if p[0] == q[0] and (p[1] + q[1]) % P == 0:
        return None
    slope = (3 * p[0] * p[0] - 3) * pow(2 * p[1], -1, P) if p == q else (q[1] - p[1]) * pow(q[0] - p[0], -1, P)
    x = (slope * slope - p[0] - q[0]) % P
    return x, (slope * (p[0] - x) - p[1]) % P


def _times(k, point):
    total = None
    while k:
        if k & 1:
            total = _add(total, point)
        point, k = _add(point, point), k >> 1
    return total


def b64(data: bytes) -> str:
    return urlsafe_b64encode(data).rstrip(b"=").decode()


def jws(header, claims, sign) -> str:
    """A compact JWS. A member set to None is left out, so tests can drop one."""
    parts = [b64(json.dumps({k: v for k, v in part.items() if v is not None}).encode()) for part in (header, claims)]
    signing = ".".join(parts)
    return f"{signing}.{b64(sign(signing.encode()))}"


class Key:
    """A P-256 key pair that signs ES256: SHA-256, then r and s as 32 bytes each."""

    def __init__(self):
        self.d = secrets.randbelow(N - 1) + 1
        self.x, self.y = _times(self.d, G)

    def jwk(self, **members):
        return {"kty": "EC", "crv": "P-256", "x": b64(self.x.to_bytes(32, "big")),
                "y": b64(self.y.to_bytes(32, "big")), **members}

    def thumbprint(self):
        """RFC 7638: SHA-256 over the required members, sorted, without spaces."""
        return b64(sha256(json.dumps(self.jwk(), sort_keys=True, separators=(",", ":")).encode()).digest())

    def sign(self, message):
        e = int.from_bytes(sha256(message).digest(), "big")
        while True:
            k = secrets.randbelow(N - 1) + 1
            r = _times(k, G)[0] % N
            s = pow(k, -1, N) * (e + r * self.d) % N
            if r and s:
                return r.to_bytes(32, "big") + s.to_bytes(32, "big")


class PoppyAgent:
    """Serves /agent.json and /jwks.json on 127.0.0.1. Set `replies[path] = (status, headers, body)` to override."""

    def __init__(self, clock=time.time):
        self.clock, self.root, self.users = clock, Key(), {}
        self.fetched, self.replies, self.cache_control = [], {}, "max-age=300"
        agent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                agent.fetched.append(self.path)
                status, headers, body = agent.reply(self.path)
                self.send_response(status)
                for name, value in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.client_id = f"{self.origin}/agent.json"
        self.metadata = {"client_id": self.client_id, "client_name": "Test Agent", "jwks_uri": f"{self.origin}/jwks.json",
                         "redirect_uris": [f"{self.origin}/callback"], "token_endpoint_auth_method": "private_key_jwt"}
        self.jwks = {"keys": [self.root.jwk(kid="root")]}

    def reply(self, path):
        if path in self.replies:
            reply = self.replies[path]
            return reply() if callable(reply) else reply
        document = {"/agent.json": self.metadata, "/jwks.json": self.jwks}.get(path)
        if document is None:
            return 404, {}, b""
        return 200, {"Content-Type": "application/json", "Cache-Control": self.cache_control}, json.dumps(document).encode()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def delegation(self, key, *, header=None, claims=None, sign=None):
        """A delegation from the root key in jwks_uri, vouching for `key` for six hours."""
        now = int(self.clock())
        return jws({"alg": "ES256", "typ": "poppy-delegation+jwt", "kid": "root", **(header or {})},
                   {"iss": self.client_id, "cnf": {"jwk": key.jwk()}, "iat": now, "exp": now + 6 * 3600,
                    "jti": secrets.token_urlsafe(16), **(claims or {})}, sign or self.root.sign)

    def delegated(self, sub):
        """The user's current delegated key and its delegation, renewed a minute before it expires."""
        key, delegation, expires = self.users.get(sub, (None, None, 0))
        if expires - 60 <= self.clock():
            key = Key()
            delegation, expires = self.delegation(key), int(self.clock()) + 6 * 3600
            self.users[sub] = key, delegation, expires
        return key, delegation

    def session(self, audience, sub, *, htm="POST", htu=None, header=None, claims=None, key=None, delegation=None):
        """A Session JWT for one request. A new `key` gets its own delegation unless one is given."""
        if key is None:
            key, own = self.delegated(sub)
        else:
            own = self.delegation(key)
        return jws({"typ": "poppy-session+jwt", "alg": "ES256", "kid": key.thumbprint(),
                    "poppy_dlg": delegation or own, **(header or {})},
                   {"iss": self.client_id, "aud": audience, "sid": secrets.token_urlsafe(16), "sub": sub, "htm": htm,
                    "htu": htu or f"{audience}/mcp", "iat": int(self.clock()), "jti": secrets.token_urlsafe(16),
                    **(claims or {})}, key.sign)
