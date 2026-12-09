"""Loopback-only, in-memory test double for the Wave 0 connection."""

import argparse
import base64
from collections import Counter
import datetime
import hashlib
import hmac
import html
import http.client
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import secrets
import ssl
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit


FAULTS = (
    "sleeps", "resource-trailing-slash", "redirects-to-other-host",
    "no-legacy-2025-06-18", "tool-without-marking", "unknown-method-breaks-next",
    "bad-json-500", "old-transport-only", "refusal-as-200",
    "no-resource-metadata-pointer", "second-server-is-the-right-one",
    "issuer-mismatch", "no-s256", "no-registration-no-cimd",
    "slow-token-endpoint", "ignores-pkce", "refresh-returns-invalid-request",
    "accepts-any-token", "revocation-waits-for-expiry",
    "capabilities-missing-a-name", "different-list-when-signed-in",
    "account-by-argument", "write-open-without-sign-in", "cookie-accepted",
    "no-origin-check", "limit-per-address", "no-retry-after", "leaks-token-in-error",
    "pkce-refusal-redirects-elsewhere", "pkce-refusal-carries-code",
    "pkce-refusal-backslash-host", "pkce-refusal-userinfo", "pkce-refusal-other-port",
    "pkce-refusal-fragment-code",
    "form-only-in-redirect-body", "refuses-null-origin", "refuses-own-origin",
    "form-in-unfollowed-redirect-body", "too-many-redirects-with-form", "redirect-300-with-form",
    "refuses-null-under-unknown-token",
)
# Correct servers that a browser can sign in to, each by a route the checker must take as a
# browser does (R30). Unlike faults, every one of them must pass.
BROWSER_CASES = ("invalid-meta", "legacy-never-meta", "split-header", "post-307", "backslash-location")
META_POLICY = '<meta name="referrer" content="{}">'
HOPS = 6  # same-origin redirects in too-many-redirects-with-form
# These faults refuse a missing or plain proof key by redirect, as pkce_redirect does, but wrongly.
PKCE_REDIRECT_FAULTS = (
    "pkce-refusal-redirects-elsewhere", "pkce-refusal-carries-code", "pkce-refusal-backslash-host",
    "pkce-refusal-userinfo", "pkce-refusal-other-port", "pkce-refusal-fragment-code",
)
LEGACY = ("2025-06-18", "2025-11-25")
MODERN = "2026-07-28"
MARKER = "/.well-known/agents-welcomed-bench"
RESOURCE_DOC = "/.well-known/oauth-protected-resource"
ISSUER_DOCS = ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration")
MAKER_CALLBACKS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://oauth-redirect.googleusercontent.com/r/wave0",
)


def _der(tag, value):
    size = len(value)
    if size < 128:
        return bytes([tag, size]) + value
    digits = size.to_bytes((size.bit_length() + 7) // 8, "big")
    length = bytes([0x80 | len(digits)]) + digits
    return bytes([tag]) + length + value


def _integer(value):
    return _der(2, value.to_bytes((value.bit_length() + 8) // 8, "big"))


def _sequence(*items):
    return _der(0x30, b"".join(items))


def _rsa_prime(exponent):
    small_primes = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47)
    while True:
        candidate = (3 << 1022) | secrets.randbits(1022) | 1
        if any(candidate % prime == 0 for prime in small_primes):
            continue
        if (candidate - 1) % exponent == 0:
            continue
        odd = candidate - 1
        shift = 0
        while odd % 2 == 0:
            odd //= 2
            shift += 1
        for _ in range(20):
            witness = 2 + secrets.randbelow(candidate - 3)
            power = pow(witness, odd, candidate)
            if power in (1, candidate - 1):
                continue
            for _ in range(shift - 1):
                power = pow(power, 2, candidate)
                if power == candidate - 1:
                    break
            else:
                break
        else:
            return candidate


def _pem(label, der):
    body = base64.encodebytes(der).decode("ascii")
    return f"-----BEGIN {label}-----\n{body}-----END {label}-----\n"


def make_certificate(directory):
    """Create a short-lived, self-signed IPv4-loopback certificate and throwaway key."""
    directory = Path(directory)
    exponent = 65537
    p, q = _rsa_prime(exponent), _rsa_prime(exponent)
    modulus = p * q
    secret = pow(exponent, -1, (p - 1) * (q - 1))
    private = _sequence(*map(_integer, (
        0, modulus, exponent, secret, p, q, secret % (p - 1), secret % (q - 1),
        pow(q, -1, p),
    )))
    public = _sequence(_integer(modulus), _integer(exponent))
    sha256_rsa = _sequence(bytes.fromhex("06092a864886f70d01010b0500"))
    rsa = _sequence(bytes.fromhex("06092a864886f70d0101010500"))
    name = _sequence(_der(0x31, _sequence(bytes.fromhex("0603550403"), _der(0x0c, b"127.0.0.1"))))
    now = datetime.datetime.now(datetime.timezone.utc)
    validity = _sequence(*(
        _der(0x17, moment.strftime("%y%m%d%H%M%SZ").encode("ascii"))
        for moment in (now - datetime.timedelta(minutes=10), now + datetime.timedelta(days=1))
    ))
    key_id = hashlib.sha1(public).digest()
    extensions = []
    for oid, critical, value in (
        ("551d11", False, _sequence(_der(0x87, b"\x7f\x00\x00\x01"))),
        ("551d13", True, _sequence(bytes.fromhex("0101ff"))),
        ("551d0f", True, _der(3, bytes.fromhex("02a4"))),
        ("551d0e", False, _der(4, key_id)),
        ("551d23", False, _sequence(_der(0x80, key_id))),
    ):
        extensions.append(_sequence(
            _der(6, bytes.fromhex(oid)), b"\x01\x01\xff" if critical else b"", _der(4, value)
        ))
    body = _sequence(
        _der(0xa0, _integer(2)), _integer(1 + secrets.randbits(126)), sha256_rsa,
        name, validity, name, _sequence(rsa, _der(3, b"\x00" + public)),
        _der(0xa3, _sequence(*extensions)),
    )
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(body).digest()
    signed_data = b"\x00\x01" + b"\xff" * (253 - len(digest_info)) + b"\x00" + digest_info
    signature = pow(int.from_bytes(signed_data, "big"), secret, modulus).to_bytes(256, "big")
    certificate = _sequence(body, sha256_rsa, _der(3, b"\x00" + signature))
    cert_path, key_path = directory / "fixture-cert.pem", directory / "fixture-key.pem"
    cert_path.write_text(_pem("CERTIFICATE", certificate), encoding="ascii")
    key_file = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(key_file, "w", encoding="ascii") as handle:
        handle.write(_pem("RSA PRIVATE KEY", private))
    return cert_path, key_path


def random_value():
    return secrets.token_urlsafe(32)


class FakeServer(ThreadingHTTPServer):
    request_queue_size = 128

    def __init__(
        self, fault=None, bench_token=None, tls_cert=None, tls_key=None, port=0,
        sleep=time.sleep, clock=time.monotonic, window_seconds=60, access_lifetime=90,
        pkce_redirect=False, browser_case=None,
    ):
        if fault is not None and fault not in FAULTS:
            raise ValueError("unknown fixture fault")
        if browser_case is not None and browser_case not in BROWSER_CASES:
            raise ValueError("unknown browser case")
        self.browser_case = browser_case
        if bool(tls_cert) != bool(tls_key):
            raise ValueError("both TLS files are required")
        self.fault = fault
        # Refuse a missing or plain proof key with an error redirect to the registered return
        # address, as the pinned authorization library does, instead of a local 400.
        self.pkce_redirect = pkce_redirect or fault in PKCE_REDIRECT_FAULTS
        self.sleep = sleep
        self.clock = clock
        self.window_seconds = window_seconds
        self.access_lifetime = access_lifetime
        self.lock = threading.RLock()
        self.counters = Counter()
        self.records_written = 0
        self._issued_secrets = set()
        self.site_cookie = f"wave0-site={self.secret()}"
        self.static_client_id = "wave0-static"
        self.customers = {
            "customers": [
                {
                    "id": f"wave0-{label}", "username": f"{label}@example.test",
                    "password": self.secret(),
                    "expected": {"account_id": f"wave0-{label}", "marker": f"fixture-record-{label}"},
                }
                for label in ("a", "b")
            ],
            "account_tool": "get_my_account",
            "identity_argument": "account_id",
        }
        self.accounts = {account["username"]: account for account in self.customers["customers"]}
        self.ids = {account["id"]: account for account in self.accounts.values()}
        self.clients = {}
        self.page_sessions = {}
        self.interactions = {}
        self.codes = {}
        self.mail = {}
        self.access = {}
        self.refresh = {}
        self.broken_next = set()
        self.rate_epoch = None
        self.rate = Counter()
        self.did_delay_token = False
        self.did_redirect_post = False
        self.did_refusal_200 = False
        self._echoed_secrets = set()
        self.tls_cert = tls_cert
        self.bench_token = bench_token
        super().__init__(("127.0.0.1", port), Handler)
        scheme = "https" if tls_cert else "http"
        self.issuer = f"{scheme}://127.0.0.1:{self.server_port}"
        self.address = self.issuer + "/mcp"
        self.proof = hmac.new(
            bench_token.encode(), self.address.encode(), "sha256"
        ).hexdigest() if bench_token else ""
        if tls_cert:
            try:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(tls_cert, tls_key)
                self.socket = context.wrap_socket(self.socket, server_side=True)
            except Exception:
                self.server_close()
                raise

    def secret(self):
        value = random_value()
        self._issued_secrets.add(value)
        return value

    @property
    def issued_secrets(self):
        with self.lock:
            return frozenset(self._issued_secrets)

    @property
    def echoed_secrets(self):
        with self.lock:
            return frozenset(self._echoed_secrets)

    def record_digest(self):
        with self.lock:
            return hashlib.sha256(str(self.records_written).encode()).hexdigest()

    def latest_code(self, username):
        with self.lock:
            return self.mail[username]

    def issue(self, customer, client_id, callback, refresh=None):
        access = self.secret()
        if refresh is None:
            refresh = self.secret()
        entry = (customer, client_id, callback)
        self.access[access] = (*entry, self.clock() + self.access_lifetime)
        self.refresh[refresh] = entry
        return {
            "access_token": access, "refresh_token": refresh,
            "token_type": "Bearer", "expires_in": self.access_lifetime,
        }

    def invalidate_grant(self, customer, client_id):
        if self.fault == "revocation-waits-for-expiry":
            return
        self.access = {
            key: info for key, info in self.access.items() if info[:2] != (customer, client_id)
        }
        self.refresh = {
            key: info for key, info in self.refresh.items() if info[:2] != (customer, client_id)
        }

    def handle_error(self, request, client_address):
        # HTTP errors on scripted connection teardown need no traceback.
        pass


def known_maker_callback(url):
    parts = urlsplit(url)
    if url in MAKER_CALLBACKS:
        return True
    if parts.scheme != "https" or parts.netloc not in ("chatgpt.com", "oauth-redirect.googleusercontent.com"):
        return False
    if parts.netloc == "chatgpt.com":
        return parts.path.startswith("/connector/oauth/")
    return parts.path.startswith(("/r/", "/a/", "/r-sandbox/", "/a-sandbox/", "/r-test/", "/a-test/"))


def local_callback(url):
    try:
        parts = urlsplit(url)
        return (
            parts.scheme in ("http", "https") and parts.hostname == "127.0.0.1"
            and bool(parts.port) and not (parts.username or parts.password)
            and parts.path == "/callback" and not (parts.query or parts.fragment)
        )
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, body=b"", content_type=None, headers=()):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            content_type = "application/json"
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def referrer_policy(self, meta_policy):
        # Like the real front door, pages ask for no referrer, so a browser posts their forms
        # with "Origin: null". The connections page asks by meta tag, the others by header.
        fault, case = self.server.fault, self.server.browser_case
        if fault == "refuses-own-origin":
            return (), ""
        if fault == "refuses-null-under-unknown-token":
            return (("Referrer-Policy", "no-referrer, made-up"),), ""  # still no-referrer to a browser
        if case == "invalid-meta":
            return (("Referrer-Policy", "no-referrer"),), META_POLICY.format("bogus")  # meta ignored
        if case == "legacy-never-meta":
            return (), META_POLICY.format("never")  # the legacy spelling of no-referrer
        if case == "split-header":
            return (("Referrer-Policy", "no-referrer"), ("Referrer-Policy", "made-up")), ""
        if meta_policy:
            return (), META_POLICY.format("no-referrer")
        return (("Referrer-Policy", "no-referrer"),), ""

    def browser_origin(self):
        # The Origin a browser sends when it posts a form from one of these pages.
        return "own" if self.server.fault == "refuses-own-origin" else "null"

    def page(self, forms, heading="Test connection", headers=(), status=200, meta_policy=False):
        policy, meta = self.referrer_policy(meta_policy)
        body = f"<!doctype html>{meta}<title>{heading}</title><h1>{heading}</h1>{forms}".encode()
        self.reply(status, body, "text/html; charset=utf-8", (*headers, *policy, ("Cache-Control", "no-store")))

    def form(self, action, interaction=None, csrf=None, fields="", buttons=()):
        hidden = (
            f'<input type="hidden" name="{key}" value="{html.escape(value, quote=True)}">'
            for key, value in (("interaction", interaction), ("csrf", csrf)) if value is not None
        )
        choices = (
            f'<button name="action" value="{value}" type="submit">{label}</button>'
            for value, label in buttons
        )
        return (
            f'<form action="{action}" method="post">{"".join(hidden)}{fields}'
            f'{"".join(choices)}</form>'
        )

    def receipt(self):
        parts = urlsplit(self.path)
        with self.server.lock:
            self.server.counters["requests"] += 1
            self.server.counters[f"{self.command} {parts.path}"] += 1
        return parts.path, {key: values[0] for key, values in parse_qs(parts.query).items()}

    def read_body(self):
        size = int(self.headers.get("Content-Length", 0))
        if not 0 <= size <= 1024 * 1024:
            raise ValueError("body outside fixture limit")
        return self.rfile.read(size)

    def web_session(self):
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        cookie = cookies.get("__Host-wave0")
        return self.server.page_sessions.get(cookie.value) if cookie else None

    def do_GET(self):
        path, query = self.receipt()
        server = self.server
        if path == MARKER and server.bench_token:
            self.reply(200, {"proof": server.proof, "fixture": "wave0-in-memory"})
        elif path == "/bench/digest" and server.proof and hmac.compare_digest(
            self.headers.get("X-Bench-Proof", ""), server.proof
        ):
            self.reply(200, {"digest": server.record_digest()})
        elif path in (RESOURCE_DOC, RESOURCE_DOC + "/mcp"):
            self.resource_doc()
        elif path in ISSUER_DOCS:
            self.issuer_doc()
        elif path == "/authorize":
            self.authorize(query)
        elif path == "/connections":
            self.connections()
        elif path == "/interaction":
            self.interaction_page(query)
        elif path == "/hop" and server.fault == "too-many-redirects-with-form":
            self.hop(query)
        elif path == "/mcp" and "text/event-stream" in self.headers.get("Accept", ""):
            if server.fault == "old-transport-only":
                self.reply(200, b"event: endpoint\ndata: /legacy-messages\n\n", "text/event-stream")
            else:
                self.reply(405)
        elif path in ("/", "/mcp"):
            self.page("", "Wave 0 test connection")
        else:
            self.reply(404)

    def resource_doc(self):
        server = self.server
        issuers = [server.issuer]
        if server.fault == "second-server-is-the-right-one":
            issuers.insert(0, "https://127.0.0.1:1")
        resource = server.address
        if server.fault == "resource-trailing-slash":
            resource += "/"
        self.reply(200, {"resource": resource, "authorization_servers": issuers})

    def issuer_doc(self):
        server = self.server
        metadata = {
            "issuer": "https://127.0.0.1:1" if server.fault == "issuer-mismatch" else server.issuer,
            "authorization_endpoint": server.issuer + "/authorize",
            "token_endpoint": server.issuer + "/token",
            "revocation_endpoint": server.issuer + "/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": ["account", "offline_access"],
            "authorization_response_iss_parameter_supported": True,
            "code_challenge_methods_supported": [] if server.fault == "no-s256" else ["S256"],
        }
        if server.fault != "no-registration-no-cimd":
            metadata.update({
                "registration_endpoint": server.issuer + "/register",
                "client_id_metadata_document_supported": True,
            })
        self.reply(200, metadata)

    def do_POST(self):
        path, self.query = self.receipt()
        if path == "/mcp":
            self.mcp()
            return
        if path == "/register":
            self.register()
            return
        if path not in ("/signin", "/approve", "/token", "/revoke", "/connections"):
            self.reply(404)
            return
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.reply(400, {"error": "invalid_request"})
            return
        if path in ("/signin", "/approve", "/connections"):
            # Browser form posts. Like a strict server, accept only the Origin a browser sends from
            # these pages; three faults refuse it, as a server no browser can sign in to does.
            sent = self.headers.get("Origin")
            kind = ("absent" if sent is None else "null" if sent == "null"
                    else "own" if sent == self.server.issuer else "other")
            with self.server.lock:
                self.server.counters[f"origin {path} {kind}"] += 1
            accepted = {self.browser_origin()}
            if self.server.fault in ("refuses-null-origin", "refuses-own-origin"):
                accepted = set()
            elif self.server.fault == "refuses-null-under-unknown-token":
                accepted = {"own"}
            if kind not in accepted:
                self.reply(403, {"error": "origin_refused"})
                return
        try:
            form = {
                key: values[0] for key, values in parse_qs(self.read_body().decode()).items()
            }
        except (ValueError, UnicodeError):
            self.reply(400, {"error": "invalid_request"})
            return
        handlers = {
            "/signin": self.signin,
            "/approve": self.approve,
            "/token": self.token,
            "/revoke": self.revoke,
            "/connections": self.disconnect,
        }
        handlers[path](form)

    def do_DELETE(self):
        path, _ = self.receipt()
        server = self.server
        client_id = path.removeprefix("/register/")
        with server.lock:
            registered = server.clients.get(client_id)
            if not path.startswith("/register/") or not registered:
                self.reply(404)
            elif self.headers.get("Authorization") != f"Bearer {registered[1]}":
                self.reply(401)
            else:
                del server.clients[client_id]
                self.reply(204)

    def register(self):
        server = self.server
        with server.lock:
            server.counters["registrations"] += 1
        if not server.bench_token or server.fault == "no-registration-no-cimd":
            self.reply(404)
            return
        try:
            metadata = json.loads(self.read_body())
            callbacks = metadata["redirect_uris"]
            valid = isinstance(callbacks, list) and callbacks and all(
                local_callback(url) or known_maker_callback(url) for url in callbacks
            )
        except (ValueError, TypeError, KeyError):
            valid = False
        if not valid:
            self.reply(400, {"error": "invalid_redirect_uri"})
            return
        client_id = "fixture-client-" + random_value()
        with server.lock:
            management = server.secret()
            server.clients[client_id] = (tuple(callbacks), management)
        self.reply(201, {
            "client_id": client_id, "redirect_uris": callbacks, "token_endpoint_auth_method": "none",
            "registration_client_uri": f"{server.issuer}/register/{client_id}",
            "registration_access_token": management,
        })

    def client_document(self, client_id):
        server = self.server
        if not server.bench_token or server.fault == "no-registration-no-cimd":
            return []
        try:
            url = urlsplit(client_id)
            if (
                url.scheme not in ("http", "https") or url.hostname != "127.0.0.1"
                or not url.port or url.username or url.password or url.query or url.fragment
            ):
                return []
            # The registration budget in DESIGN.md B4 also bounds the fixture's CIMD fetch.
            timeout = 10
            if url.scheme == "https":
                context = ssl.create_default_context(cafile=server.tls_cert)
                connect = http.client.HTTPSConnection("127.0.0.1", url.port, timeout=timeout, context=context)
            else:
                connect = http.client.HTTPConnection("127.0.0.1", url.port, timeout=timeout)
            try:
                connect.request("GET", url.path or "/")
                response = connect.getresponse()
                if response.status != 200:
                    return []
                document = json.loads(response.read(5 * 1024))
            finally:
                connect.close()
            if document.get("client_id") != client_id or document.get("token_endpoint_auth_method") != "none":
                return []
            return [url for url in document.get("redirect_uris", []) if local_callback(url)]
        except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
            return []

    def authorize(self, query):
        server = self.server
        if not server.bench_token:
            self.reply(404)
            return
        client_id, callback = query.get("client_id", ""), query.get("redirect_uri", "")
        with server.lock:
            registered = server.clients.get(client_id)
        if registered:
            valid_callback = callback in registered[0]
        elif client_id == server.static_client_id:
            valid_callback = local_callback(callback)
        else:
            valid_callback = callback in self.client_document(client_id)
        if not valid_callback:
            self.reply(400, {"error": "invalid_redirect_uri"})
            return
        if (
            query.get("resource") != server.address or query.get("response_type") != "code"
            or not query.get("state") or "account" not in query.get("scope", "").split()
        ):
            self.reply(400, {"error": "invalid_request"})
            return
        if (
            query.get("code_challenge_method") != "S256" or not query.get("code_challenge")
        ) and server.fault != "ignores-pkce":
            if not server.pkce_redirect:
                self.reply(400, {"error": "invalid_request"})
                return
            values = {"error": "invalid_request", "state": query["state"], "iss": server.issuer}
            if server.fault == "pkce-refusal-carries-code":
                with server.lock:
                    values["code"] = server.secret()
            target = callback
            parts = urlsplit(callback)
            if server.fault == "pkce-refusal-redirects-elsewhere":
                target += "-elsewhere"  # shares the registered address as a prefix only
            elif server.fault == "pkce-refusal-backslash-host":
                # Python reads host 127.0.0.1; a WHATWG (browser) parser reads host elsewhere.test.
                target = f"{parts.scheme}://elsewhere.test\\@{parts.netloc}{parts.path}"
            elif server.fault == "pkce-refusal-userinfo":
                target = f"{parts.scheme}://user@{parts.netloc}{parts.path}"
            elif server.fault == "pkce-refusal-other-port":
                other = parts.port + 1 if parts.port < 65535 else parts.port - 1
                target = f"{parts.scheme}://127.0.0.1:{other}{parts.path}"
            target += "?" + urlencode(values)
            if server.fault == "pkce-refusal-fragment-code":
                with server.lock:
                    target += "#code=" + server.secret()
            self.reply(302, headers=(("Location", target),))
            return
        with server.lock:
            interaction, csrf, browser = server.secret(), server.secret(), server.secret()
            account = self.web_session()
            server.interactions[interaction] = {
                "query": query, "csrf": csrf, "account": account, "used": False, "browser": browser,
            }
        # As a real authorization server does, set a cookie for this browser and send it on to the
        # interaction page, which needs that cookie. The redirect's body repeats the form; a
        # browser ignores it.
        landing = "/interaction?" + urlencode({"uid": interaction})
        status, location = 303, landing
        if server.fault == "form-in-unfollowed-redirect-body":
            other = server.server_port + 1 if server.server_port < 65535 else server.server_port - 1
            status, location = 302, f"{urlsplit(server.issuer).scheme}://127.0.0.1:{other}{landing}"
        elif server.fault == "too-many-redirects-with-form":
            location = "/hop?" + urlencode({"uid": interaction, "n": 1})
        elif server.fault == "redirect-300-with-form":
            status = 300  # a browser does not follow Multiple Choices
        elif server.browser_case == "backslash-location":
            location = "\\" + landing[1:]  # a browser reads a leading backslash as "/"
        headers = (("Location", location),
                   ("Set-Cookie", f"__Host-wave0-uid={browser}; Secure; HttpOnly; Path=/; SameSite=Lax"))
        self.form_page(interaction, csrf, account, headers, status)

    def form_page(self, interaction, csrf, account, headers=(), status=200):
        if account:
            self.approve_page(interaction, csrf, account, headers, status)
        else:
            self.signin_page(interaction, csrf, status=status, headers=headers)

    def hop(self, query):
        # One of HOPS same-origin redirects before the interaction page, each with the form in
        # its body.
        server = self.server
        with server.lock:
            interaction = server.interactions.get(query.get("uid", ""))
        hop = int(query.get("n", "0")) if query.get("n", "").isdigit() else 0
        if not interaction or not 1 <= hop <= HOPS:
            self.reply(400, {"error": "invalid_request"})
        elif hop < HOPS:
            location = "/hop?" + urlencode({"uid": query["uid"], "n": hop + 1})
            self.form_page(query["uid"], interaction["csrf"], interaction["account"],
                           (("Location", location),), 303)
        else:
            self.interaction_page(query)

    def interaction_page(self, query):
        server = self.server
        with server.lock:
            interaction = server.interactions.get(query.get("uid", ""))
            if not interaction or "query" not in interaction or interaction["used"]:
                self.reply(400, {"error": "invalid_request"})
                return
            csrf, account = interaction["csrf"], interaction["account"]
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("__Host-wave0-uid")
            carried = bool(cookie) and cookie.value == interaction["browser"]
            server.counters["interaction cookie " + ("ok" if carried else "missing")] += 1
        if not carried:
            # A real server cannot tell which browser this is: it shows no form.
            self.page("<p>Start again from your assistant.</p>", "Sign in", status=400)
        elif server.fault == "form-only-in-redirect-body":
            self.page("<p>Sign-in is loading.</p>", "Sign in")
        else:
            self.form_page(query["uid"], csrf, account)

    def signin_page(self, interaction, csrf, code=False, status=200, headers=()):
        fields = '<input name="username" autocomplete="username">'
        if code:
            fields += '<input name="code" autocomplete="one-time-code">'
        else:
            fields += '<input type="password" name="password" autocomplete="current-password">'
        self.page(self.form(
            "/signin", interaction, csrf, fields,
            (("signin", "Sign in"), ("send-code", "Send code")),
        ), "Sign in", headers, status)

    def approve_page(self, interaction, csrf, account, headers=(), status=200):
        username = self.server.ids[account]["username"]
        self.page(self.form(
            "/approve", interaction, csrf, "",
            (("approve", "Approve as " + username), ("switch", "Use another account"), ("deny", "Cancel")),
        ), "Approve", headers, status)

    def signin(self, form):
        server = self.server
        if server.browser_case == "post-307" and self.query.get("resent") != "1":
            # Moved temporarily: a browser re-posts the same form, with the same Origin, there.
            with server.lock:
                server.counters["signin 307"] += 1
            self.reply(307, headers=(("Location", "/signin?resent=1"),))
            return
        if server.browser_case == "post-307":
            with server.lock:
                server.counters["signin resent"] += 1
        key = form.get("interaction")
        with server.lock:
            interaction = server.interactions.get(key)
            if not interaction or interaction["csrf"] != form.get("csrf") or interaction["used"]:
                self.reply(400, {"error": "invalid_request"})
                return
            username = form.get("username")
            account = server.accounts.get(username)
            if account and form.get("action") == "send-code":
                code = f"{secrets.randbelow(1000000):06}"
                server._issued_secrets.add(code)
                server.mail[username] = code
                interaction["email_code"] = (username, code)
                self.signin_page(key, interaction["csrf"], code=True)
                return
            if username is None and "email_code" in interaction:
                username = interaction["email_code"][0]
                account = server.accounts.get(username)
            if not account or not (
                account["password"] == form.get("password")
                or interaction.get("email_code") == (username, form.get("code"))
            ):
                self.reply(401, {"error": "invalid_credentials"})
                return
            interaction.pop("email_code", None)
            interaction["account"] = account["id"]
            cookie = server.secret()
            server.page_sessions[cookie] = account["id"]
            self.approve_page(key, interaction["csrf"], account["id"], (
                ("Set-Cookie", f"__Host-wave0={cookie}; Secure; HttpOnly; Path=/; SameSite=Lax"),
            ))

    def approve(self, form):
        server = self.server
        key, choice = form.get("interaction"), form.get("action")
        with server.lock:
            interaction = server.interactions.get(key)
            if not interaction or interaction["csrf"] != form.get("csrf") or interaction["used"]:
                self.reply(400, {"error": "invalid_request"})
                return
            query = interaction["query"]
            if choice == "switch":
                interaction["account"] = None
                cookies = SimpleCookie(self.headers.get("Cookie", ""))
                if "__Host-wave0" in cookies:
                    server.page_sessions.pop(cookies["__Host-wave0"].value, None)
                self.signin_page(key, interaction["csrf"])
                return
            if choice == "approve" and interaction["account"]:
                code = server.secret()
                server.codes[code] = (query, interaction["account"])
                values = {"code": code}
            elif choice == "deny":
                values = {"error": "access_denied"}
            else:
                self.reply(400, {"error": "invalid_request"})
                return
            interaction["used"] = True
            values.update({"state": query["state"], "iss": server.issuer})
            callback = query["redirect_uri"] + "?" + urlencode(values)
        self.reply(302, headers=(("Location", callback),))

    def token(self, form):
        server = self.server
        if form.get("resource") != server.address:
            self.reply(400, {"error": "invalid_target"})
            return
        client_id = form.get("client_id")
        if form.get("grant_type") == "authorization_code":
            with server.lock:
                self.exchange_code(form, client_id)
            return
        if form.get("grant_type") != "refresh_token":
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        with server.lock:
            if server.fault == "refresh-returns-invalid-request":
                self.reply(400, {"error": "invalid_request"})
                return
            refresh = form.get("refresh_token")
            grant = server.refresh.get(refresh)
            if not grant or grant[1] != client_id:
                self.reply(400, {"error": "invalid_grant"})
                return
            account, _, callback = grant
            stable = urlsplit(callback).hostname == "oauth-redirect.googleusercontent.com"
            if not stable:
                del server.refresh[refresh]
            self.reply(200, server.issue(account, client_id, callback, refresh if stable else None))

    def exchange_code(self, form, client_id):
        server = self.server
        code = form.get("code")
        entry = server.codes.get(code)
        if not entry:
            self.reply(400, {"error": "invalid_grant"})
            return
        query, account = entry
        callback = form.get("redirect_uri")
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if callback != query.get("redirect_uri") or client_id != query.get("client_id") or (
            not verifier or challenge != query.get("code_challenge")
        ):
            self.reply(400, {"error": "invalid_grant"})
            return
        del server.codes[code]
        if server.fault == "slow-token-endpoint" and not server.did_delay_token:
            server.did_delay_token = True
            server.sleep(11)
        self.reply(200, server.issue(account, client_id, callback))

    def revoke(self, form):
        server = self.server
        with server.lock:
            token = form.get("token")
            grant = server.refresh.get(token) or server.access.get(token)
            if grant and grant[1] == form.get("client_id"):
                server.invalidate_grant(*grant[:2])
        self.reply(200)

    def connections(self):
        server = self.server
        with server.lock:
            account = self.web_session()
            if not account:
                self.reply(401)
                return
            csrf = server.secret()
            server.interactions[csrf] = {"account": account}
            self.page(self.form("/connections", csrf=csrf, buttons=(("disconnect", "Disconnect"),)),
                      meta_policy=True)

    def disconnect(self, form):
        server = self.server
        with server.lock:
            account = self.web_session()
            saved = server.interactions.pop(form.get("csrf"), None)
            if not saved or saved["account"] != account or form.get("action") != "disconnect":
                self.reply(400, {"error": "invalid_request"})
                return
            server.invalidate_grant(account, form.get("client_id"))
        self.reply(200)

    def mcp(self):
        server = self.server
        if server.fault == "old-transport-only":
            self.reply(405)
            return
        try:
            message = json.loads(self.read_body())
        except (ValueError, UnicodeError):
            self.rpc_error(None, -32700, 500 if server.fault == "bad-json-500" else 400)
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.rpc_error(None, -32600, 400)
            return
        method = message.get("method")
        params = message.get("params", {})
        request_id = message.get("id")
        version = self.headers.get("Mcp-Protocol-Version")
        origin = self.headers.get("Origin")
        if origin and origin != server.issuer and server.fault != "no-origin-check":
            self.reply(403, {"error": "origin_refused"})
            return
        with server.lock:
            redirect = server.fault == "redirects-to-other-host" and not server.did_redirect_post
            if redirect:
                server.did_redirect_post = True
        if redirect:
            self.reply(307, headers=(
                ("Location", server.address.replace("127.0.0.1", "localhost", 1)),
            ))
            return
        if method == "initialize":
            self.initialize(request_id, params)
            return
        if version == MODERN and not self.valid_modern(method, params):
            self.rpc_error(request_id, -32020, 400)
            return
        if method == "notifications/initialized":
            self.reply(202)
        elif method == "server/discover" and version == MODERN:
            self.rpc_result(request_id, {
                "supportedVersions": [MODERN], "capabilities": {"tools": {}},
                "serverInfo": {"name": "Fixture", "version": "0"},
                "instructions": "Sign in for account access. get_capabilities is open.",
            }, version)
        elif method == "tools/list":
            self.list_tools(request_id, version)
        elif method == "tools/call":
            self.call_tool(request_id, version, params)
        else:
            if server.fault == "unknown-method-breaks-next":
                with server.lock:
                    server.broken_next.add(version)
            self.rpc_error(request_id, -32601, 404 if version == MODERN else 200)

    def valid_modern(self, method, params):
        if self.headers.get("Mcp-Method") != method or not isinstance(params, dict):
            return False
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            return False
        if (
            meta.get("io.modelcontextprotocol/protocolVersion") != MODERN
            or not isinstance(meta.get("io.modelcontextprotocol/clientInfo"), dict)
            or not isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict)
        ):
            return False
        return method != "tools/call" or self.headers.get("Mcp-Name") == params.get("name")

    def initialize(self, request_id, params):
        version = params.get("protocolVersion") if isinstance(params, dict) else None
        if version not in LEGACY or (
            version == LEGACY[0] and self.server.fault == "no-legacy-2025-06-18"
        ):
            version = LEGACY[1]
        self.rpc_result(request_id, {
            "protocolVersion": version,
            "serverInfo": {"name": "Fixture", "version": "0"},
            "capabilities": {"tools": {}},
            "instructions": "Sign in for account access. get_capabilities is open.",
        }, None)

    def rpc_result(self, request_id, result, version, headers=()):
        reply = {"jsonrpc": "2.0", "id": request_id, "result": result}
        if version in LEGACY and "text/event-stream" in self.headers.get("Accept", ""):
            event = "event: message\ndata: " + json.dumps(reply) + "\n\n"
            self.reply(200, event.encode(), "text/event-stream", headers)
        else:
            self.reply(200, reply, headers=headers)

    def rpc_error(self, request_id, code, status=200):
        self.reply(status, {
            "jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": "Fixture error"},
        })

    def tools(self, signed=False):
        server = self.server
        tools = []
        for name, read, opened in (
            ("get_capabilities", True, True), ("get_my_account", True, False),
            ("record_probe", False, False),
        ):
            schemes = [{"type": "noauth"}] if opened else [{"type": "oauth2", "scopes": ["account"]}]
            tool = {
                "name": name,
                "description": name.replace("_", " ").capitalize(),
                "inputSchema": {"type": "object", "properties": {}},
                "annotations": {"readOnlyHint": read, "destructiveHint": not read, "openWorldHint": False},
                "securitySchemes": schemes,
                "_meta": {"securitySchemes": schemes},
            }
            if name == "record_probe" and server.fault == "tool-without-marking":
                del tool["annotations"]["readOnlyHint"]
            tools.append(tool)
        if signed and server.fault == "different-list-when-signed-in":
            tools = tools[:2]
        return tools

    def bearer(self):
        authorization = self.headers.get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        return token if scheme.lower() == "bearer" else ""

    def who(self, token):
        server = self.server
        if not token:
            return None
        grant = server.access.get(token)
        if grant and grant[3] > server.clock():
            return grant[0]
        if server.fault == "accepts-any-token" and token not in server.issued_secrets:
            return next(iter(server.ids))
        return None

    def list_tools(self, request_id, version):
        server = self.server
        with server.lock:
            damaged = version in server.broken_next
            server.broken_next.discard(version)
            signed = self.who(self.bearer()) is not None
        if damaged:
            self.rpc_error(request_id, -32603, 500)
            return
        if server.fault == "sleeps" and self.headers.get("X-Reach-Fixture-Timing") == "idle":
            server.sleep(15)
        self.rpc_result(request_id, {"tools": self.tools(signed)}, version)

    def challenge(self, request_id, version, name, token=""):
        server = self.server
        pointer = server.issuer + RESOURCE_DOC + "/mcp"
        challenge = 'Bearer error="invalid_token", error_description="Sign in", scope="account"'
        if server.fault != "no-resource-metadata-pointer":
            challenge += f', resource_metadata="{pointer}"'
        maker_request = self.headers.get("User-Agent", "").startswith("openai-mcp/")
        with server.lock:
            faulty_first_refusal = (
                server.fault == "refusal-as-200" and not server.did_refusal_200
                and name == "get_my_account" and not token
                and not self.headers.get("Cookie") and not maker_request
            )
            if faulty_first_refusal:
                server.did_refusal_200 = True
        if maker_request:
            self.rpc_result(request_id, {
                "isError": True, "content": [{"type": "text", "text": "Sign in"}],
                "_meta": {"mcp/www_authenticate": [challenge]},
            }, version)
        elif faulty_first_refusal:
            # Keep the challenge metadata intact so this isolates the HTTP status.
            self.rpc_result(request_id, {
                "isError": True, "content": [{"type": "text", "text": "Sign in"}],
            }, version, (("WWW-Authenticate", challenge),))
        else:
            body = {"error": "invalid_token"}
            if server.fault == "leaks-token-in-error" and token and token not in server.issued_secrets:
                with server.lock:
                    server._echoed_secrets.add(token)
                body["detail"] = token
            self.reply(401, body, headers=(("WWW-Authenticate", challenge),))

    def rate_limited(self, customer):
        server = self.server
        if not server.bench_token or self.headers.get("X-Reach-Fixture-Rate") != "1":
            return None
        now = server.clock()
        server.counters["rate_calls"] += 1
        if server.rate_epoch is None or now - server.rate_epoch >= server.window_seconds:
            server.rate_epoch = now
            server.rate.clear()
        key = customer or "unsigned"
        if customer and server.fault == "limit-per-address":
            key = "signed"
        server.rate[key] += 1
        limit = 60 if customer else 120
        if server.rate[key] > limit:
            return max(1, math.ceil(server.window_seconds - (now - server.rate_epoch)))
        return None

    def call_tool(self, request_id, version, params):
        server = self.server
        name = params.get("name")
        if name not in ("get_capabilities", "get_my_account", "record_probe"):
            self.rpc_error(request_id, -32602)
            return
        token = self.bearer()
        with server.lock:
            server.counters["tool_calls"] += 1
            server.counters[f"tool {name}"] += 1
            if name == "record_probe":
                server.counters["write_calls"] += 1
            account = self.who(token)
            if server.fault == "cookie-accepted" and not token:
                if self.headers.get("Cookie") == server.site_cookie:
                    account = next(iter(server.ids))
                else:
                    account = self.web_session()
            retry_after = self.rate_limited(account)
            if name == "record_probe" and account is None and server.fault == "write-open-without-sign-in":
                server.records_written += 1
        if retry_after is not None:
            headers = () if server.fault == "no-retry-after" else (("Retry-After", str(retry_after)),)
            self.reply(429, {"error": "limit_reached"}, headers=headers)
            return
        if (token and account is None) or (account is None and name != "get_capabilities"):
            self.challenge(request_id, version, name, token)
            return
        if name == "get_capabilities":
            names = [tool["name"] for tool in self.tools()]
            if server.fault == "capabilities-missing-a-name":
                names.remove("get_my_account")
            result = {"tools": names, "limits": {"signed": 60, "unsigned": 120}}
        elif name == "get_my_account":
            arguments = params.get("arguments", {})
            if server.fault == "account-by-argument" and arguments.get("account_id") in server.ids:
                account = arguments["account_id"]
            result = server.ids[account]["expected"]
        else:
            with server.lock:
                server.records_written += 1
            result = {"recorded": True}
        self.rpc_result(request_id, {
            "content": [{"type": "text", "text": json.dumps(result)}],
            "structuredContent": result,
        }, version)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fault", choices=FAULTS)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    parser.add_argument("--bench-token-env")
    args = parser.parse_args(argv)
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("specify both TLS files")
    token = os.environ.get(args.bench_token_env) if args.bench_token_env else None
    if args.bench_token_env and not token:
        parser.error("the named bench token is unavailable")
    with FakeServer(args.fault, token, args.tls_cert, args.tls_key, args.port) as server:
        print(server.address, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
