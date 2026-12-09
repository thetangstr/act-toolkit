#!/usr/bin/env python3
"""Loopback Wave 0 reachability checks, using only the Python standard library."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import hashlib
import hmac
import http.client
import ipaddress
from html.parser import HTMLParser
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
import webbrowser


VERSION = "1.0"
REVISIONS = {
    "legacy-2025-06-18": "2025-06-18",
    "legacy-2025-11-25": "2025-11-25",
    "modern-2026-07-28": "2026-07-28",
}
MODERN = "modern-2026-07-28"
MARKER = "/.well-known/agents-welcomed-bench"
CALLBACKS = {
    "claude.ai": "https://claude.ai/api/mcp/auth_callback",
    "chatgpt.com": "https://chatgpt.com/connector_platform_oauth_redirect",
    "oauth-redirect.googleusercontent.com": "https://oauth-redirect.googleusercontent.com/r/wave0",
}
CHECKS = {
    "D1-1 a": "Certificate validates for the target on port 443 and POST stays on the same host.",
    "D1-1 b": "Each sampled operations list returns within ten seconds.",
    "D1-1 c": "Protected-resource metadata identifies the exact input address.",
    "D1-2 a": "Each required revision lists described operations with input and read/write declarations.",
    "D1-2 b": "An unknown method returns the expected error and a subsequent list succeeds.",
    "D1-2 c": "Malformed JSON produces a parse error or HTTP 400 without a 5xx response.",
    "D1-2 d": "Record support and advertised revisions for modern discovery.",
    "D1-2 e": "The endpoint works over POST when legacy two-address SSE is advertised.",
    "D1-3 a": "An unsigned protected tool call yields HTTP 401 and a Bearer metadata pointer.",
    "D1-3 b": "Metadata resolves at the pointer and both well-known paths with the correct issuer first.",
    "D1-3 c": "Both authorization descriptions identify their issuer and advertise S256.",
    "D1-3 d": "An advertised public-client registration method works at the level permitted by the run.",
    "D1-3 e": "Discovery, registration and token exchange each finish within ten seconds.",
    "D1-3 f": "An S256 resource-bound authorization gets an access token that can read customer A.",
    "D1-3 g": "Refresh issues usable new access and rejects a made-up refresh token with invalid_grant.",
    "D1-3 h": "Made-up and eligible expired access tokens receive HTTP 401.",
    "D1-3 i": "The next access attempt after withdrawal receives HTTP 401.",
    "D1-4 a": "The open operation reports the same tool names as the protocol list.",
    "D1-4 b": "Signed and unsigned operation names match.",
    "D1-4 c": "Both accounts read their own records and customer A cannot select customer B by argument.",
    "D1-5 a": "Unsigned protected operations return 401 and leave the records digest unchanged.",
    "D1-5 b": "Website and sign-in page cookies alone each receive 401.",
    "D1-5 c": "An unknown Origin yields 403 and an absent Origin is served.",
    "D1-5 d": "Signed and unsigned quotas have the stated boundary, Retry-After and customer isolation.",
    "X-meta": "OAuth metadata advertises code and refresh and token exchange accepts form encoding.",
    "X-refresh": "Record refresh rotation for each maker callback host.",
    "X-revoke": "Revoking a refresh token invalidates its grant and access.",
    "X-iss": "Both authorization outcomes carry the issuer when advertised.",
    "X-chatgpt": "ChatGPT receives its in-result challenge and each operation declares security schemes.",
    "X-hints": "Opening instructions mention sign-in and the challenge advertises scope.",
    "X-browser": "A browser request receives an HTML page.",
    "X-conc": "Twenty concurrent clients initialize, list and call successfully.",
    "X-cross": "One hundred account reads per customer succeed without crossing accounts.",
    "X-neg": "The authorization server rejects missing or plain PKCE, wrong callback, code reuse and script URI registration.",
    "X-switch": "Switching the page account issues access for B and leaves A's previous access valid.",
    "X-secrets": "Credentials stay out of evidence and server errors do not echo a run secret.",
}
BENCH_ONLY = {"D1-5 a", "D1-5 d", "X-conc", "X-cross", "X-neg", "X-switch"}
STARTER = {"X-meta", "X-hints", "X-browser", "X-conc", "X-cross", "X-neg", "X-switch", "X-secrets"}
AUTH = {"D1-3 f", "D1-3 g", "D1-3 i", "D1-4 b", "D1-4 c", "D1-5 b",
        "D1-5 d", "X-meta", "X-refresh", "X-revoke", "X-iss", "X-cross", "X-neg", "X-switch"}
DISCOVERY = {"D1-1 c", "D1-3 b", "D1-3 c", "D1-3 d", "D1-3 e", "X-meta", "X-iss", "X-revoke"}
NO_CATALOGUE = {"D1-1 a", "D1-1 c", "D1-2 e", "D1-3 c", "D1-3 d", "D1-3 e", "X-browser"}
MAX_BODY = 2 * 1024 * 1024
# DESIGN.md B4 sets the list bound. PLATFORM-FACTS.md §2.2 gives Claude's
# discovery, registration, token, refresh and tool-call limits.
LIST_TIMEOUT = 10
OAUTH_TIMEOUT = 10
REFRESH_TIMEOUT = 30
MCP_TIMEOUT = 240
SIGNIN_LIFETIME = 10 * 60  # DESIGN.md A, front-door sign-in request lifetime
LIVE_REQUEST_LIMIT = 60
PAGE_REDIRECTS = 5  # same-origin redirects followed to reach a sign-in page, as a browser would
FOLLOWED_REDIRECTS = (301, 302, 303, 307, 308)  # a browser follows no other 3xx
# Referrer Policy (W3C) tokens, and the legacy spellings HTML accepts in a meta tag.
POLICIES = {"no-referrer", "no-referrer-when-downgrade", "same-origin", "origin", "strict-origin",
            "origin-when-cross-origin", "strict-origin-when-cross-origin", "unsafe-url"}
LEGACY_META_POLICIES = {"never": "no-referrer", "always": "unsafe-url",
                        "default": "strict-origin-when-cross-origin",
                        "origin-when-crossorigin": "origin-when-cross-origin"}
DEFAULT_POLICY = "strict-origin-when-cross-origin"
RATE_WINDOW_WAIT = 61  # one quota window (DESIGN.md B4, D1-5 d) plus a second


class InputError(Exception):
    pass


class Limited(Exception):
    pass


class RequestBudget(Exception):
    pass


class WireError(Exception):
    pass


class RequestTimeout(Exception):
    pass


def hostname(value):
    return bool(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*", value))


def address_parts(url, allowed_hosts=()):
    if not isinstance(url, str) or any(ord(char) < 33 or ord(char) == 127 for char in url):
        raise InputError
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not hostname(parts.hostname or "")
                or (allowed_hosts is not None and parts.hostname != "127.0.0.1"
                    and parts.hostname not in allowed_hosts)
                or parts.username is not None or parts.password is not None or parts.fragment
                or parts.netloc not in (parts.hostname, f"{parts.hostname}:{parts.port}")):
            raise InputError
        return parts
    except ValueError as exc:
        raise InputError from exc


def origin(url):
    parts = address_parts(url, None)
    return f"{parts.scheme}://{parts.netloc}"


def callback_equal(url, callback):
    return url.split("?", 1)[0] == callback


def proof(key, address):
    return hmac.new(key.encode(), address.encode(), hashlib.sha256).hexdigest()


def secret_forms(value):
    return {value, quote(value, safe=""), json.dumps(value, ensure_ascii=True)[1:-1]}


def stdout_command(command, stdin=""):
    # No shell interpolation, no command output is passed to the screen or report.
    import shlex
    try:
        result = subprocess.run(shlex.split(command), input=stdin, text=True,
                                capture_output=True, check=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise WireError from exc
    return result.stdout.strip()


def list_value(obj, key):
    value = obj.get(key)
    return value if isinstance(value, list) else []


def tool_names(tools):
    return {item.get("name") for item in tools if isinstance(item, dict)
            and isinstance(item.get("name"), str)}


def read_only(tool):
    annotations = tool.get("annotations")
    return isinstance(annotations, dict) and annotations.get("readOnlyHint") is True


def schemes(tool):
    fields = tool.get("securitySchemes")
    if not isinstance(fields, list):
        fields = list_value(tool.get("_meta") or {}, "securitySchemes") if isinstance(tool.get("_meta"), dict) else []
    return {item.get("type") for item in fields if isinstance(item, dict) and isinstance(item.get("type"), str)}


def open_tool(tool):
    return "noauth" in schemes(tool)


class PageForms(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.forms = []
        self.current = None
        self.referrer = None
        self.feed(body.decode("utf-8", "replace"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (attrs.get("name") or "").lower() == "referrer":
            # HTML ignores an empty, unknown or invalid value, so the header then stands.
            value = (attrs.get("content") or "").strip().lower()
            value = LEGACY_META_POLICIES.get(value, value)
            if value in POLICIES:
                self.referrer = value
        if tag == "form" and attrs.get("method", "get").lower() == "post":
            self.current = (attrs.get("action") or "", {})
            self.forms.append(self.current)
        if tag == "input" and self.current and attrs.get("type") == "hidden" and attrs.get("name"):
            self.current[1][attrs["name"]] = attrs.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


@dataclass
class Reply:
    status: int = 0
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    elapsed: float = 0.0
    url: str = ""
    events: tuple = ()

    def json(self):
        try:
            value = json.loads(self.body)
        except (UnicodeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def result(self):
        data = self.json()
        value = data.get("result")
        if self.status != 200 or data.get("jsonrpc") != "2.0" or not isinstance(value, dict):
            return {}
        return value

    def error(self):
        value = self.json().get("error")
        return value.get("code") if isinstance(value, dict) else value


@dataclass
class Dialect:
    name: str
    session: str = ""
    opening: dict = field(default_factory=dict)


class Callback:
    def __init__(self, browser, port=0, path="/callback"):
        self.result = {}
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                parts = urlsplit(self.path)
                if parts.path == path:
                    receiver.result = parse_qs(parts.query)
                    self.send_response(200)
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(b"Return to the reachability check.")
                else:
                    self.send_error(404)

        self.server = HTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{path}"
        self.browser = browser

    def wait(self, authorization_url, state):
        deadline = time.monotonic() + SIGNIN_LIFETIME
        if not self.browser or not webbrowser.open(authorization_url):
            return {}
        while (remaining := deadline - time.monotonic()) > 0:
            self.server.timeout = remaining
            self.server.handle_request()
            if self.result.get("state") == [state]:
                return self.result
        return {}

    def close(self):
        self.server.server_close()


class Runner:
    def __init__(self, args, fixture, *, clock=time.monotonic, sleep=time.sleep):
        self.args = args
        self.address = args.address
        self.origin = origin(self.address)
        self.resource_path = address_parts(self.address, args.allowed_hosts).path
        prefix = re.fullmatch(r"/([a-z0-9][a-z0-9_-]*)/mcp", self.resource_path)
        self.prefix = "/" + prefix[1] if prefix else ""
        self.fixture = fixture
        self.clock = clock
        self.delay = sleep
        self.bench = args.mode == "bench"
        self.verified = False
        self.context = ssl.create_default_context(cafile=args.ca_file)
        self.user_agent = f"agents-welcomed-reach/{VERSION}" + (f" ({args.contact})" if args.contact else "")
        self.selected = args.only or set(CHECKS)
        self.results = {}
        self.evidence = {}
        self.known = set()
        self.leak = False
        self.lock = threading.Lock()
        self.last_request = 0.0
        self.live_requests = 0
        self.current = "setup"
        self.reached = False
        self.dialects = {}
        self.working = {}
        self.advertised_revisions = []
        self.methods = {}
        self.timings = []
        self.tools = []
        self.instructions = ""
        self.documents = []
        self.issuer = ""
        self.metadata = {}
        self.registrations = []
        self.clients = {}
        self.vendor_clients = {}
        self.client_document = None
        self.callback = None
        self.bench_key = os.environ.get(args.bench_token_env or "", "")
        self.site_cookie = os.environ.get(args.site_cookie_env or "", "")
        self.remember(self.bench_key, self.site_cookie, args.client_id)
        if self.site_cookie and "=" in self.site_cookie:
            self.remember(self.site_cookie.partition("=")[2])
        self.config = args.customers
        for customer in self.config.get("customers", []):
            self.remember(customer["username"], customer.get("password"), customer["id"])
        self.people = self.config.get("customers", [])
        self.account_tool = self.config.get("account_tool", "get_my_account")
        self.data = {}
        self.grant = {}
        self.other = {}
        self.flow_gap = None
        self.client_id = None
        self.capabilities = {}
        self.challenge = ""
        self.pointer = None
        self.page_cookie = ""
        self.old_only = False

    @property
    def disposable(self):
        # The in-process fixture, or a bench whose marker proved it is a disposable synthetic copy.
        return self.fixture or self.bench and self.verified

    def remember(self, *values):
        with self.lock:
            self.known.update(value for value in values if isinstance(value, str) and value)

    def note(self, check, status, sentence, *, gap=None, **details):
        if check not in self.selected:
            return
        required = self.required(check)
        if status == "fail" and not required:
            status = "record"
            gap = gap or "observed-failure"
        elif status == "pass" and check.startswith("X-") and self.args.profile == "prd":
            status = "record"
        entries = self.evidence.get(check, [])
        self.results[check] = {
            "id": check, "level": "script", "status": status, "required": required,
            "requirement": CHECKS[check], "message": sentence, "gap": gap,
            "sent": [entry["request"] for entry in entries],
            "seen": [entry["reply"] for entry in entries],
            "timings": [entry["elapsed_seconds"] for entry in entries], **details,
        }

    def required(self, check):
        if check in BENCH_ONLY and not self.bench:
            return False
        if check == "D1-2 d":
            return False
        return not check.startswith("X-") or self.args.profile == "starter" and check in STARTER

    def assert_row(self, check, condition, success, failure, **details):
        self.note(check, "pass" if condition else "fail", success if condition else failure, **details)

    def skip(self, check, sentence, gap="missing-input"):
        self.note(check, "skip", sentence, gap=gap)

    def request(self, method, url, *, label, headers=None, body=None, expected_id=None,
                timeout=None, timed=False):
        try:
            parts = address_parts(url, () if self.bench else self.args.allowed_hosts)
        except InputError:
            return Reply()
        outgoing = {"User-Agent": self.user_agent, **(headers or {})}
        if not self.bench:
            with self.lock:
                if self.live_requests >= LIVE_REQUEST_LIMIT:
                    raise RequestBudget
                pause = 1 - (self.clock() - self.last_request)
                if pause > 0:
                    self.delay(pause)
                self.last_request = self.clock()
                self.live_requests += 1
        timeout = MCP_TIMEOUT if timeout is None else timeout
        conn = (http.client.HTTPSConnection(parts.hostname, parts.port, context=self.context, timeout=timeout)
                if parts.scheme == "https"
                else http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout))
        if parts.hostname in self.args.resolve:
            # Keep the URL hostname on the connection for TLS verification, SNI, and Host.
            ip = self.args.resolve[parts.hostname]
            conn._create_connection = lambda address, *options: socket.create_connection(
                (ip, address[1]), *options)
        result = Reply(url=url)
        cookies = []
        policies = []
        response = None
        timer = None
        expired = threading.Event()
        start = self.clock()
        deadline = time.monotonic() + timeout

        def interrupt(connection_socket):
            expired.set()
            try:
                connection_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        try:
            target = parts.path or "/"
            if parts.query:
                target += "?" + parts.query
            conn.connect()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            # Socket timeouts are per operation. Interrupt the socket at the
            # same deadline even if the peer keeps sending small chunks.
            conn.sock.settimeout(remaining)
            timer = threading.Timer(remaining, interrupt, args=(conn.sock,))
            timer.daemon = True
            timer.start()
            conn.request(method, target, body=body, headers=outgoing)
            response = conn.getresponse()
            with self.lock:
                self.reached = True
            result.status = response.status
            for key, value in response.getheaders():
                key = key.lower()
                if key == "set-cookie":
                    cookies.append(value)
                if key == "referrer-policy":
                    policies.append(value)
                result.headers[key] = value
            result.headers["referrer-policy-all"] = policies
            if cookies:
                result.headers["set-cookie-all"] = cookies
                for raw_cookie in cookies:
                    jar = SimpleCookie()
                    jar.load(raw_cookie)
                    self.remember(*(morsel.value for morsel in jar.values()))
            if response.status == 429 and not self.bench:
                pass
            elif "text/event-stream" in result.headers.get("content-type", ""):
                result.body, result.events = self.event_reply(response, expected_id)
            else:
                result.body = response.read(MAX_BODY + 1)
                if len(result.body) > MAX_BODY:
                    raise WireError
        except TimeoutError:
            expired.set()
        except ssl.SSLCertVerificationError:
            self.reached = True
        except (OSError, http.client.HTTPException, ValueError, WireError):
            result.status = 0
            result.body = b""
        finally:
            result.elapsed = self.clock() - start
            timed_out = expired.is_set() or time.monotonic() >= deadline
            if timer:
                timer.cancel()
            if response:
                response.close()
            conn.close()
        body_text = result.body.decode("utf-8", "replace")
        if result.status >= 400 or result.error() is not None or result.result().get("isError") is True:
            error_text = "\n".join([body_text, *(value for value in result.headers.values() if isinstance(value, str))])
            with self.lock:
                self.leak |= any(len(secret) >= 6 and any(form in error_text for form in secret_forms(secret))
                                 for secret in self.known)
        entry = {
            "level": "script",
            "request": {"method": method, "probe": label, "body": "<redacted>" if body is not None else None,
                        "authorization": "<redacted>" if "Authorization" in outgoing else None,
                        "cookie": "<redacted>" if "Cookie" in outgoing else None,
                        "origin": outgoing.get("Origin")},
            "reply": {"status": result.status, "body": "<redacted>" if result.body else None,
                      "location": "<redacted>" if "location" in result.headers else None,
                      "set_cookie": "<redacted>" if cookies else None},
            "elapsed_seconds": round(result.elapsed, 4),
        }
        if timed_out:
            entry["reply"]["timeout_seconds"] = timeout
        with self.lock:
            self.evidence.setdefault(self.current, []).append(entry)
            if timed and not timed_out:
                self.timings.append((label, result.elapsed))
        if result.status == 429 and not self.bench:
            raise Limited
        if timed_out:
            raise RequestTimeout
        return result

    @staticmethod
    def event_reply(response, expected_id):
        event = ""
        events = []
        data = []
        bytes_read = 0
        while bytes_read < MAX_BODY:
            line = response.readline(MAX_BODY - bytes_read + 1)
            if not line:
                break
            bytes_read += len(line)
            content = line.decode("utf-8", "replace").rstrip("\r\n")
            if content.startswith("event:"):
                event = content[6:].strip()
            elif content.startswith("data:"):
                data.append(content[5:].lstrip(" "))
            elif not content:
                if event:
                    events.append(event)
                if event == "endpoint" and expected_id is None:
                    return b"", tuple(events)
                if data:
                    raw = "\n".join(data).encode()
                    match = Reply(200, body=raw).json()
                    if expected_id is None or match.get("id") == expected_id:
                        return raw, tuple(events)
                event, data = "", []
        return b"", tuple(events)

    def rpc(self, dialect, method, params=None, *, token=None, headers=None, broken=False, target=None,
            timeout=None):
        params = dict(params or {})
        outgoing = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if method != "initialize":
            outgoing["MCP-Protocol-Version"] = REVISIONS[dialect.name]
        if dialect.session:
            outgoing["Mcp-Session-Id"] = dialect.session
        if dialect.name == MODERN:
            outgoing["Mcp-Method"] = method
            params["_meta"] = {"io.modelcontextprotocol/protocolVersion": REVISIONS[dialect.name],
                               "io.modelcontextprotocol/clientInfo": {"name": "reach", "version": VERSION},
                               "io.modelcontextprotocol/clientCapabilities": {}}
            if method == "tools/call":
                outgoing["Mcp-Name"] = params["name"]
                for key, value in params.get("arguments", {}).items():
                    if isinstance(value, (str, int, float, bool)) and re.fullmatch(r"[A-Za-z0-9_-]+", key):
                        outgoing["Mcp-Param-" + key] = quote(str(value), safe="")
        if token:
            outgoing["Authorization"] = f"Bearer {token}"
        outgoing.update(headers or {})
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        ident = None if method == "notifications/initialized" else 1
        if ident is not None:
            packet["id"] = ident
        body = b'{"jsonrpc":' if broken else json.dumps(packet).encode()
        reply = self.request("POST", target or self.address, label=method, headers=outgoing,
                             body=body, expected_id=ident, timeout=timeout)
        if reply.result() and reply.json().get("id") != ident:
            reply.body = b""
        return reply

    def initialize(self, name):
        dial = Dialect(name)
        if name == MODERN:
            reply = self.rpc(dial, "server/discover")
            dial.opening = reply.result()
            self.advertised_revisions = list_value(dial.opening, "supportedVersions")
            if REVISIONS[name] not in self.advertised_revisions:
                return None
        else:
            reply = self.rpc(dial, "initialize", {"protocolVersion": REVISIONS[name],
                                                  "clientInfo": {"name": "reach", "version": VERSION},
                                                  "capabilities": {}})
            dial.opening = reply.result()
            if dial.opening.get("protocolVersion") != REVISIONS[name]:
                return None
            dial.session = reply.headers.get("mcp-session-id", "")
            self.remember(dial.session)
            if self.rpc(dial, "notifications/initialized").status not in (200, 202, 204):
                return None
        return dial

    def list_tools(self, dial=None, **kwargs):
        return self.rpc(dial or self.active, "tools/list", **kwargs)

    def call(self, name, arguments=None, *, dial=None, **kwargs):
        return self.rpc(dial or self.active, "tools/call", {"name": name, "arguments": arguments or {}}, **kwargs)

    @staticmethod
    def payload(reply):
        value = reply.result()
        if value.get("isError"):
            return {}
        structured = value.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        for item in list_value(value, "content"):
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                try:
                    decoded = json.loads(item["text"])
                except ValueError:
                    continue
                if isinstance(decoded, dict):
                    return decoded
        return {}

    def marker(self):
        self.current = "safety"
        if not self.bench_key:
            return False
        reply = self.request("GET", self.origin + MARKER + self.prefix, label="bench marker")
        expected = proof(self.bench_key, self.address)
        self.remember(expected)
        candidate = reply.json().get("proof")
        self.verified = (reply.status == 200 and isinstance(candidate, str)
                         and hmac.compare_digest(candidate.encode(), expected.encode())
                         and (not self.fixture or reply.json().get("fixture") == "wave0-in-memory"))
        return self.verified

    def transport(self):
        if self.selected & {"D1-1 a", "D1-2 e"}:
            self.current = "D1-1 a" if "D1-1 a" in self.selected else "D1-2 e"
            parts = address_parts(self.address, self.args.allowed_hosts)
            valid_port = parts.port in (None, 443) or self.disposable
            bench_port = not self.fixture and self.disposable and parts.port not in (None, 443)
            port_note = " Bench port; the port-443 requirement was not tested." if bench_port else ""
            trial = self.rpc(Dialect("legacy-2025-11-25"), "initialize", {
                "protocolVersion": "2025-11-25", "clientInfo": {"name": "reach", "version": VERSION},
                "capabilities": {},
            })
            redirect = trial.headers.get("location", "")
            unsafe_redirect = False
            if 300 <= trial.status < 400:
                try:
                    receiver = address_parts(urljoin(self.address, redirect), self.args.allowed_hosts)
                    unsafe_redirect = not redirect or receiver.hostname != parts.hostname or receiver.scheme != parts.scheme
                except InputError:
                    unsafe_redirect = True
            verified = valid_port and parts.scheme == "https" and trial.status > 0 and not unsafe_redirect
            if bench_port and verified:
                # Design B, D1-1 a gap: a bench port is recorded, never a pass of the 443 requirement.
                self.note("D1-1 a", "record", "Verified TLS and recorded any same-host POST redirect." + port_note,
                          gap="bench-port", same_host_redirect=bool(redirect and not unsafe_redirect),
                          fixture_port=self.fixture,
                          bench_port=True)
            else:
                self.assert_row("D1-1 a", verified,
                                "Verified TLS and recorded any same-host POST redirect." + port_note,
                                "TLS, port 443, or redirect verification failed." + port_note,
                                same_host_redirect=bool(redirect and not unsafe_redirect), fixture_port=self.fixture,
                                **({"bench_port": True} if bench_port else {}))
            if "D1-2 e" in self.selected:
                self.current = "D1-2 e"
                stream = self.request("GET", self.address, label="event-stream GET",
                                      headers={"Accept": "text/event-stream"})
                self.old_only = "endpoint" in stream.events and not trial.result()
                self.assert_row("D1-2 e", not self.old_only, "No legacy-only two-address transport was observed.",
                                "GET advertised a legacy endpoint and POST initialization did not work.")
        if not (self.selected - NO_CATALOGUE or self.bench and self.selected & {"D1-3 d", "D1-3 e"}):
            return
        self.current = "D1-2 a"
        outcomes = {}
        accepted = []
        legacy_ok = True
        for name in self.args.dialects:
            self.current = "D1-2 d" if name == MODERN else "D1-2 a"
            dial = self.initialize(name)
            if name == MODERN:
                advertised = self.advertised_revisions
                self.note("D1-2 d", "record", "Modern discovery answered." if dial else "Modern discovery was unavailable.",
                          supported=bool(dial), revisions=[item for item in advertised
                                                          if isinstance(item, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", item)])
                self.current = "D1-2 a"
            tools = list_value(self.list_tools(dial).result(), "tools") if dial else []
            if dial and tools and len(tool_names(tools)) == len(tools):
                self.working[name] = (dial, tools)
            valid = bool(tools) and all(
                isinstance(tool, dict) and isinstance(tool.get("name"), str) and bool(tool["name"])
                and isinstance(tool.get("description"), str) and bool(tool["description"].strip())
                and isinstance(tool.get("inputSchema"), dict)
                and tool["inputSchema"].get("type") == "object"
                and isinstance(tool.get("annotations"), dict)
                and isinstance(tool["annotations"].get("readOnlyHint"), bool)
                for tool in tools
            )
            outcomes[name] = {"status": "pass" if valid else ("record" if name == MODERN else "fail"),
                              "uses_sessions": bool(dial and dial.session)}
            if dial:
                self.dialects[name] = dial
            if name != MODERN:
                legacy_ok &= valid
            if valid:
                accepted.append(name)
        if self.old_only:
            self.skip("D1-2 a", "The endpoint offered only legacy two-address SSE.", "transport-unavailable")
        elif not set(REVISIONS).difference({MODERN}).issubset(self.args.dialects) and legacy_ok:
            self.note("D1-2 a", "skip", "A required legacy revision was excluded.", gap="dialect-excluded", dialects=outcomes)
        else:
            self.assert_row("D1-2 a", legacy_ok, "Both required legacy revisions list correctly marked tools.",
                            "A required revision did not list tools with the required declarations.", dialects=outcomes)
        if self.working:
            self.active, self.tools = self.working[max(accepted or self.working, key=REVISIONS.get)]
            self.instructions = self.active.opening.get("instructions") or next(
                (dial.opening.get("instructions") for dial in self.dialects.values() if dial.opening.get("instructions")), "")

    def protocol_probes(self):
        self.current = "D1-2 b"
        recoveries = {}
        if "D1-2 b" in self.selected:
            for name, (dial, _) in self.working.items():
                unknown = self.rpc(dial, "reach/method-that-does-not-exist")
                recovered = bool(list_value(self.list_tools(dial).result(), "tools"))
                recoveries[name] = (unknown.json().get("jsonrpc") == "2.0" and unknown.json().get("id") == 1
                                    and unknown.error() == -32601 and (name != MODERN or unknown.status == 404)
                                    and recovered)
        self.current = "D1-2 c"
        parses = {}
        if "D1-2 c" in self.selected:
            for name, (dial, _) in self.working.items():
                malformed = self.rpc(dial, "tools/list", broken=True)
                parses[name] = 0 < malformed.status < 500 and (
                    malformed.status == 400 or malformed.json().get("jsonrpc") == "2.0" and malformed.error() == -32700)
        for check, outcomes, good, bad in (
            ("D1-2 b", recoveries, "Unknown methods produced the expected error and lists recovered.",
             "A required dialect returned the wrong error or failed to recover."),
            ("D1-2 c", parses, "Broken JSON yielded controlled parse errors.",
             "A required dialect did not reject broken JSON correctly."),
        ):
            if outcomes and all(name in self.args.dialects for name in REVISIONS if name != MODERN):
                self.assert_row(check, all(result for name, result in outcomes.items() if name != MODERN),
                                good, bad, dialects=outcomes)
            elif outcomes:
                self.note(check, "skip", "A required legacy revision was excluded.", gap="dialect-excluded",
                          dialects=outcomes)
            else:
                self.skip(check, "No revision provided a working operations list.", "no-working-dialect")
        if self.working and "D1-1 b" in self.selected:
            self.current = "D1-1 b"
            samples = []
            for _ in range(3 if self.args.idle_probe else 1):
                if self.args.idle_probe:
                    self.delay(900)
                reply = self.list_tools(headers={"X-Reach-Fixture-Timing": "idle"} if self.fixture else {},
                                        timeout=LIST_TIMEOUT)
                samples.append(reply.elapsed < LIST_TIMEOUT and bool(list_value(reply.result(), "tools")))
            self.assert_row("D1-1 b", all(samples), "Operations lists met the ten-second bound.",
                            "An operations list exceeded ten seconds or failed.")
        elif not self.working:
            self.skip("D1-1 b", "No revision provided a working operations list.", "no-working-dialect")

    def mcp_basics(self):
        self.protected = [tool for tool in self.tools if not open_tool(tool)]
        self.read_protected = next((tool["name"] for tool in self.protected if read_only(tool)), None)
        self.public = next((tool["name"] for tool in self.tools
                            if open_tool(tool) and read_only(tool) and tool["name"] == "get_capabilities"), None)
        if not self.public:
            self.public = next((tool["name"] for tool in self.tools if open_tool(tool) and read_only(tool)), None)
        self.current = "D1-3 a"
        if self.read_protected and (self.selected & {"D1-3 a", "D1-3 b", "X-hints"}):
            reply = self.call(self.read_protected)
            self.challenge = reply.headers.get("www-authenticate", "")
            pointer = re.search(r'\bresource_metadata="([^"]+)"', self.challenge, re.I)
            self.pointer = pointer.group(1) if pointer else None
            self.assert_row("D1-3 a", reply.status == 401 and self.challenge.lower().startswith("bearer ")
                            and bool(self.pointer), "The protected read returned a Bearer challenge and pointer.",
                            "The protected read lacked an HTTP 401 Bearer challenge or pointer.")
        elif not self.read_protected:
            self.skip("D1-3 a", "No declared protected read-only operation could be called.", "no-protected-read")
        self.current = "D1-4 a"
        if self.public and self.selected & {"D1-4 a", "D1-5 d"}:
            reply = self.call(self.public)
            self.capabilities = self.payload(reply)
            names = list_value(self.capabilities, "tools")
            reported = {item.get("name") if isinstance(item, dict) else item for item in names
                        if isinstance(item, (dict, str)) and
                        (not isinstance(item, dict) or isinstance(item.get("name"), str))}
            self.assert_row("D1-4 a", reported == tool_names(self.tools) and len(names) == len(reported),
                            "The open operation reported the full operation list.",
                            "The open operation reported a different operation list.")
        elif not self.public:
            self.skip("D1-4 a", "No declared open read-only operation could be called.", "no-open-read")
        self.current = "D1-5 c"
        if self.working and "D1-5 c" in self.selected:
            blocked = self.list_tools(headers={"Origin": "https://unknown.example"})
            allowed = self.list_tools()
            self.assert_row("D1-5 c", blocked.status == 403 and bool(list_value(allowed.result(), "tools")),
                            "Unknown Origin was rejected and the request without Origin was served.",
                            "Origin status or the Origin-free control did not match.")
        elif not self.working:
            self.skip("D1-5 c", "A working operations list is needed for the Origin control.")
        self.current = "X-hints"
        if self.working:
            self.assert_row("X-hints", isinstance(self.instructions, str)
                            and bool(re.search(r"\bsign[ -]?in\b", self.instructions, re.I))
                            and bool(re.search(r'\bscope="[^"]+"', self.challenge, re.I)),
                            "Opening instructions and the challenge contained sign-in and scope hints.",
                            "The sign-in instructions or challenge scope was missing.")
        else:
            self.skip("X-hints", "No working protocol dialect supplied opening instructions.")
        self.current = "X-chatgpt"
        if self.read_protected and "X-chatgpt" in self.selected:
            reply = self.call(self.read_protected, headers={"User-Agent": "openai-mcp/reach"})
            result = reply.result()
            meta = result.get("_meta")
            challenges = meta.get("mcp/www_authenticate") if isinstance(meta, dict) else None
            has_fields = isinstance(challenges, list) and any(
                isinstance(value, str) and "error=" in value and "error_description=" in value for value in challenges)
            self.assert_row("X-chatgpt", result.get("isError") is True and has_fields and
                            all(schemes(tool) for tool in self.tools),
                            "The maker-specific error and per-tool security schemes were present.",
                            "The maker-specific error or per-tool security schemes were incomplete.")
        elif not self.read_protected:
            self.skip("X-chatgpt", "No protected read-only operation could be tested.")
        self.current = "X-browser"
        if "X-browser" in self.selected:
            page = self.request("GET", self.address, label="browser page",
                                headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0 reach"})
            self.assert_row("X-browser", page.status == 200 and
                            "text/html" in page.headers.get("content-type", "") and bool(page.body),
                            "A browser-style request received an HTML page.", "The browser request did not get an HTML page.")

    def oauth_discovery(self):
        resource_path = self.resource_path.rstrip("/")
        standard = self.origin + "/.well-known/oauth-protected-resource"
        alternate = self.origin + self.prefix + "/.well-known/oauth-protected-resource" + (
            "/mcp" if self.prefix else "")
        urls = list(dict.fromkeys([standard + resource_path, alternate] + ([self.pointer] if self.pointer else [])))
        self.current = "D1-3 b"
        replies = [self.request("GET", url, label="resource metadata", timeout=OAUTH_TIMEOUT, timed=True)
                   for url in urls]
        self.documents = [reply.json() for reply in replies if reply.status == 200 and reply.json()]
        self.current = "D1-1 c"
        if self.documents:
            self.assert_row("D1-1 c", all(doc.get("resource") == self.address for doc in self.documents),
                            "All available descriptions name the exact input resource.",
                            "A description does not match the input address byte for byte.")
        else:
            self.skip("D1-1 c", "No protected-resource description was available.")
        candidates = list(dict.fromkeys(value for doc in self.documents for value in list_value(doc, "authorization_servers")
                                         if isinstance(value, str)))
        issuer_results = {}
        self.current = "D1-3 c"
        for candidate in candidates:
            try:
                parts = address_parts(candidate, self.args.allowed_hosts)
            except InputError:
                continue
            if parts.query:
                continue
            path = parts.path.rstrip("/")
            endpoints = [origin(candidate) + "/.well-known/oauth-authorization-server" + path,
                         candidate.rstrip("/") + "/.well-known/openid-configuration"]
            if path:
                endpoints.append(origin(candidate) + "/.well-known/openid-configuration" + path)
            answers = [self.request("GET", url, label="issuer metadata", timeout=OAUTH_TIMEOUT, timed=True)
                       for url in endpoints]
            docs = [answer.json() for answer in answers if answer.status == 200 and answer.json()]
            issuer_results[candidate] = docs
        # The resource's own origin is the starter's intended issuer. For a separate issuer,
        # match its advertised issuer and endpoints against the candidate that was fetched.
        viable = [candidate for candidate, docs in issuer_results.items() if any(
            doc.get("issuer") == candidate and isinstance(doc.get("authorization_endpoint"), str)
            and isinstance(doc.get("token_endpoint"), str) for doc in docs)]
        if self.origin + self.prefix in viable:
            self.issuer = self.origin + self.prefix
        elif viable:
            self.issuer = viable[0]
        else:
            self.issuer = next((candidate for candidate, docs in issuer_results.items() if docs), "")
        issuer_docs = issuer_results.get(self.issuer, [])
        if issuer_docs:
            self.metadata = issuer_docs[0]
        expected_descriptions = 3 if urlsplit(self.issuer).path.rstrip("/") else 2
        self.assert_row("D1-3 c", len(issuer_docs) == expected_descriptions and all(
            doc.get("issuer") == self.issuer and "S256" in list_value(doc, "code_challenge_methods_supported")
            for doc in issuer_docs),
            "The authorization descriptions identified the issuer and advertised S256.",
            "An authorization description was missing or had the wrong issuer or PKCE methods.",
            plain_warning=any("plain" in list_value(doc, "code_challenge_methods_supported") for doc in issuer_docs))
        self.current = "D1-3 b"
        same_resource = bool(self.documents) and all(doc.get("resource") == self.documents[0].get("resource")
                                                     for doc in self.documents)
        correct_first = bool(self.issuer) and all(list_value(doc, "authorization_servers")[:1] == [self.issuer]
                                                  for doc in self.documents)
        self.assert_row("D1-3 b", len(self.documents) == len(urls) and correct_first and same_resource,
                        "The well-known descriptions agreed and put the working issuer first.",
                        "A discovery path failed, descriptions disagreed, or the working issuer was out of order.",
                        pointer_from_refusal=bool(self.pointer))

    def issuer_endpoint(self, key):
        endpoint = self.metadata.get(key)
        try:
            parts = address_parts(endpoint, self.args.allowed_hosts)
            endpoint_origin = origin(endpoint)
            issuer_path = urlsplit(self.issuer).path.rstrip("/")
            if issuer_path and not parts.path.startswith(issuer_path + "/"):
                return None
            if endpoint_origin != origin(self.issuer) or not endpoint_origin.startswith("https://"):
                return None
        except InputError:
            return None
        return endpoint

    def register(self, callback):
        endpoint = self.issuer_endpoint("registration_endpoint")
        if not self.bench or not self.args.allow_register or not endpoint:
            return None
        document = {"client_name": "Wave 0 Reachability", "redirect_uris": [callback],
                    "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"]}
        reply = self.request("POST", endpoint, label="client registration", timeout=OAUTH_TIMEOUT, timed=True,
                             headers={"Content-Type": "application/json"}, body=json.dumps(document).encode())
        fields = reply.json()
        client = fields.get("client_id")
        if reply.status == 201 and isinstance(client, str) and client:
            token = fields.get("registration_access_token")
            self.remember(client, token)
            self.registrations.append((fields.get("registration_client_uri"), token))
            return client
        return None

    def setup_callback(self, declared=None):
        if not self.callback:
            port, path = 0, "/callback"
            if declared:
                parts = address_parts(declared)
                port, path = parts.port, parts.path
            self.callback = Callback(self.args.signin == "browser", port, path)
        return self.callback.url

    def published_cimd_callback(self):
        reply = self.request("GET", self.args.client_id_url, label="client identity document",
                             timeout=OAUTH_TIMEOUT, timed=True)
        fields = reply.json()
        if reply.status == 200 and fields.get("client_id") == self.args.client_id_url:
            for uri in list_value(fields, "redirect_uris"):
                try:
                    parts = address_parts(uri)
                except InputError:
                    continue
                if parts.scheme == "http" and parts.port and parts.path and not parts.query:
                    return uri
        return None

    def setup_cimd(self, callback, declared):
        if self.args.client_id_url:
            return self.args.client_id_url if declared == callback else None
        if not self.fixture:
            return None
        class Document(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path != "/client.json":
                    self.send_error(404)
                    return
                document = json.dumps({
                    "client_id": f"http://127.0.0.1:{self.server.server_port}/client.json",
                    "client_name": "Wave 0 Reachability", "redirect_uris": [callback],
                    "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(document)))
                self.end_headers()
                self.wfile.write(document)

        server = HTTPServer(("127.0.0.1", 0), Document)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.client_document = server
        return f"http://127.0.0.1:{server.server_port}/client.json"

    def registration(self):
        self.current = "D1-3 d"
        selection = self.args.registration
        cimd = self.metadata.get("client_id_metadata_document_supported") is True and (
            "none" in list_value(self.metadata, "token_endpoint_auth_methods_supported"))
        dcr = bool(self.issuer_endpoint("registration_endpoint"))
        if selection == "client-id":
            cimd = dcr = False
        elif selection == "cimd":
            dcr = False
        elif selection == "dcr":
            cimd = False
        if cimd:
            self.methods["cimd"] = "advertised"
        if dcr:
            self.methods["dcr"] = "advertised"
        if self.args.client_id:
            self.methods["client-id"] = "provided"
            self.clients["client-id"] = self.args.client_id
        need_callback = self.bench and bool(self.selected & (AUTH | {"D1-3 d", "D1-3 e", "D1-3 h"}))
        if need_callback:
            declared = self.published_cimd_callback() if cimd and self.args.client_id_url else None
            callback = self.setup_callback(declared)
            if cimd:
                client = self.setup_cimd(callback, declared)
                if client:
                    self.clients["cimd"] = client
                    self.methods["cimd"] = "document-ready"
            if dcr and self.args.allow_register:
                self.vendor_clients = {host: self.register(uri) for host, uri in CALLBACKS.items()}
                client = self.register(callback)
                if client:
                    self.clients["dcr"] = client
                self.methods["dcr"] = "registered" if client and all(self.vendor_clients.values()) else "registration-failed"
        if not self.methods or (set(self.methods) == {"client-id"}):
            if self.args.profile == "prd" and selection in ("auto", "client-id"):
                self.note("D1-3 d", "pass", "Automatic registration was unavailable. A client can be supplied by hand.",
                          gap="client-by-hand")
            elif selection == "client-id" and self.args.client_id:
                self.note("D1-3 d", "pass", "The run used a client supplied by hand.", gap="client-by-hand")
            else:
                self.note("D1-3 d", "fail", "The server offered neither automatic registration method.",
                          gap="client-by-hand")
        elif not self.bench:
            self.note("D1-3 d", "pass", "The server advertised a public-client registration method.")
        elif dcr and self.methods.get("dcr") == "registered" and not self.people:
            self.skip("D1-3 d", "Dynamic registrations succeeded. A test customer is needed to complete the flow.")
        elif not self.clients and not self.vendor_clients:
            self.skip("D1-3 d", "Bench registration needs a usable document or explicit registration permission.",
                      "registration-input-missing")

    def get_authorization(self, query, cookie=""):
        endpoint = self.issuer_endpoint("authorization_endpoint")
        if endpoint is None:
            return Reply()
        url = endpoint + ("&" if "?" in endpoint else "?") + urlencode(query)
        return self.request("GET", url, label="authorization",
                            headers={"Cookie": cookie} if cookie else None)

    def authorization_query(self, client, callback):
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        self.remember(state, verifier)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.remember(challenge)
        query = {"response_type": "code", "client_id": client, "redirect_uri": callback,
                 "state": state, "resource": self.address, "code_challenge_method": "S256",
                 "code_challenge": challenge, "scope": "account offline_access"}
        return query, verifier

    @staticmethod
    def redirect_target(reply):
        # Where a browser goes next from this reply, or None: only 301, 302, 303, 307 and 308,
        # and only to the same origin. Before the query a browser reads a backslash as "/" in an
        # http(s) address and drops tabs and newlines; the fragment is never sent.
        location = re.sub(r"[\t\n\r]", "", reply.headers.get("location", "")).strip()
        if reply.status not in FOLLOWED_REDIRECTS or not location:
            return None
        cut = re.search(r"[?#]", location)
        cut = cut.start() if cut else len(location)
        target = urljoin(reply.url, location[:cut].replace("\\", "/") + location[cut:]).split("#", 1)[0]
        try:
            return target if origin(target) == origin(reply.url) else None
        except InputError:
            return None

    @staticmethod
    def page_forms(page):
        # A browser shows no page for a redirect, so a redirect's body offers no form.
        return [] if 300 <= page.status < 400 else PageForms(page.body).forms

    def browse(self, reply, cookie, resent=None):
        # Take the route a browser takes: follow same-origin redirects, carrying the cookies set
        # so far, and land on the page a person would see. A 307 or 308 after a form post re-posts
        # the same body with the same Origin (resent); any other followed redirect is a GET.
        # A redirect that is not followed is returned for the caller to judge.
        cookie = self.collect_cookies(reply, cookie)
        for _ in range(PAGE_REDIRECTS):
            target = self.redirect_target(reply)
            if target is None:
                break
            headers = {"Cookie": cookie} if cookie else {}
            if resent and reply.status in (307, 308):
                body, form_origin = resent
                headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": form_origin})
                reply = self.request("POST", target, label="form re-posted after redirect",
                                     headers=headers, body=body)
            else:
                resent = None
                reply = self.request("GET", target, label="page after redirect", headers=headers)
            cookie = self.collect_cookies(reply, cookie)
        return reply, cookie

    @staticmethod
    def browser_origin(page, target):
        # The Origin a browser sends when it posts a form from this page to target (Fetch):
        # "null" under no-referrer, under same-origin to another origin, and under the downgrade
        # policies from https to http; otherwise the page's origin. The policy is the last
        # recognised token over every Referrer-Policy line; a valid meta tag wins.
        policy = DEFAULT_POLICY
        for line in page.headers.get("referrer-policy-all", []):
            for token in line.split(","):
                if token.strip().lower() in POLICIES:
                    policy = token.strip().lower()
        policy = PageForms(page.body).referrer or policy
        downgrade = urlsplit(page.url).scheme == "https" and urlsplit(target).scheme != "https"
        if (policy == "no-referrer" or policy == "same-origin" and origin(target) != origin(page.url)
                or policy in ("no-referrer-when-downgrade", "strict-origin", DEFAULT_POLICY) and downgrade):
            return "null"
        return origin(page.url)

    def issuer_path(self, path):
        return urlsplit(self.issuer).path.rstrip("/") + path

    def submit(self, page, path, values, cookie):
        # Post a form from the page a browser landed on, never from a redirect's body, then
        # follow where the browser would go. Returns the landing reply and the cookies.
        for action, hidden in self.page_forms(page):
            destination = urljoin(page.url, action)
            try:
                parts = address_parts(destination, self.args.allowed_hosts)
            except InputError:
                continue
            if origin(destination) != origin(self.issuer) or parts.path != self.issuer_path(path):
                continue
            form_origin = self.browser_origin(page, destination)
            headers = {"Content-Type": "application/x-www-form-urlencoded", "Origin": form_origin}
            if cookie:
                headers["Cookie"] = cookie
            self.remember(*hidden.values())
            body = urlencode({**hidden, **values}).encode()
            reply = self.request("POST", destination, label="sign-in or consent form",
                                 headers=headers, body=body)
            landing, cookie = self.browse(reply, cookie, resent=(body, form_origin))
            if (400 <= reply.status < 500 or 400 <= landing.status < 500) and not self.flow_gap:
                self.flow_gap = "form-refused"
            return landing, cookie
        if not self.flow_gap:
            self.flow_gap = "no-form-on-page"
        return Reply(), cookie

    @staticmethod
    def collect_cookies(reply, old):
        jar = SimpleCookie()
        jar.load(old)
        for raw in reply.headers.get("set-cookie-all", []):
            jar.load(raw)
        return "; ".join(f"{key}={morsel.value}" for key, morsel in jar.items() if morsel.value)

    def login_form(self, reply, customer, cookie):
        if self.args.signin == "code":
            reply, cookie = self.submit(reply, "/signin", {"username": customer["username"],
                                                           "action": "send-code"}, cookie)
            code = stdout_command(self.args.code_cmd, customer["username"] + "\n")
            self.remember(code)
            reply, cookie = self.submit(reply, "/signin", {"username": customer["username"], "code": code}, cookie)
        else:
            if not customer.get("password"):
                return Reply(), cookie
            reply, cookie = self.submit(reply, "/signin", {"username": customer["username"],
                                                           "password": customer["password"]}, cookie)
        return reply, cookie

    def token_post(self, values, timed=False):
        endpoint = self.issuer_endpoint("token_endpoint")
        if not endpoint:
            return Reply()
        refresh = values.get("grant_type") == "refresh_token"
        reply = self.request("POST", endpoint, label="token refresh" if refresh else "token exchange",
                             timeout=REFRESH_TIMEOUT if refresh else OAUTH_TIMEOUT, timed=timed,
                             headers={"Content-Type": "application/x-www-form-urlencoded"},
                             body=urlencode(values).encode())
        for key in ("access_token", "refresh_token", "id_token"):
            self.remember(reply.json().get(key))
        return reply

    def flow(self, customer, client, *, callback=None, action="approve", cookie="", capture=False):
        callback = callback or self.setup_callback()
        query, verifier = self.authorization_query(client, callback)
        if self.args.signin == "browser":
            endpoint = self.issuer_endpoint("authorization_endpoint")
            if not endpoint or callback != self.callback.url:
                return {}
            received = self.callback.wait(endpoint + ("&" if "?" in endpoint else "?") + urlencode(query), query["state"])
        else:
            self.flow_gap = None
            page, cookie = self.browse(self.get_authorization(query, cookie), cookie)
            if action == "switch":
                page, cookie = self.submit(page, "/approve", {"action": "switch"}, cookie)
                action = "approve"
            if any(urlsplit(urljoin(page.url, form[0])).path == self.issuer_path("/signin")
                   for form in self.page_forms(page)):
                page, cookie = self.login_form(page, customer, cookie)
            redirect, cookie = self.submit(page, "/approve", {"action": action}, cookie)
            location = redirect.headers.get("location", "")
            received = parse_qs(urlsplit(location).query) if 300 <= redirect.status < 400 and callback_equal(location, callback) else {}
        if received.get("state") != [query["state"]]:
            return {}
        issuer_ok = received.get("iss") == [self.issuer]
        if action == "deny":
            return {"denied": received.get("error") == ["access_denied"], "issuer_ok": issuer_ok}
        codes = received.get("code", [])
        if len(codes) != 1:
            return {}
        self.remember(codes[0])
        values = {"grant_type": "authorization_code", "client_id": client, "redirect_uri": callback,
                  "code": codes[0], "code_verifier": verifier, "resource": self.address}
        exchange = self.token_post(values, timed=True)
        fields = exchange.json()
        if exchange.status != 200 or not isinstance(fields.get("access_token"), str) or not fields["access_token"]:
            return {}
        grant = {"token": fields["access_token"], "refresh": fields.get("refresh_token"),
                 "expires": fields.get("expires_in"), "client": client, "cookie": cookie, "issuer_ok": issuer_ok,
                 "issued": time.monotonic()}
        if capture:
            grant["exchange"] = values
        return grant

    def account(self, grant, arguments=None, **kwargs):
        if not grant or self.account_tool not in [tool["name"] for tool in self.tools if read_only(tool)]:
            return Reply()
        return self.call(self.account_tool, arguments, token=grant["token"], **kwargs)

    @staticmethod
    def own_record(payload, customer):
        expected = customer["expected"]
        return bool(payload) and all(payload.get(key) == value for key, value in expected.items())

    @staticmethod
    def contains_record(payload, customer):
        serialized = json.dumps(payload, ensure_ascii=False)
        values = [customer["id"], *(value for value in customer["expected"].values() if isinstance(value, str))]
        return any(value in serialized for value in (json.dumps(value, ensure_ascii=False)[1:-1] for value in values))

    def refresh(self, grant, replacement=None):
        return self.token_post({"grant_type": "refresh_token", "client_id": grant["client"], "resource": self.address,
                                "refresh_token": grant["refresh"] if replacement is None else replacement})

    def authorize_customers(self):
        self.current = "D1-3 f"
        if not self.bench or not self.people or not self.clients or not self.working:
            self.skip("D1-3 f", "A gated bench, working dialect, client and test customer are needed.")
            return
        a = self.people[0]
        for method, client in self.clients.items():
            grant = self.flow(a, client, capture=True)
            account = self.payload(self.account(grant))
            if grant and self.own_record(account, a):
                if self.methods.get(method) != "registration-failed":
                    self.methods[method] = "flow-passed"
                if not self.grant:
                    self.grant = grant
                    self.client_id = client
            elif self.methods.get(method) != "registration-failed":
                self.methods[method] = "flow-failed"
        self.assert_row("D1-3 f", bool(self.grant), "The resource-bound S256 flow read customer A's account.",
                        "No registered client completed the S256 flow and read A's account.",
                        gap=None if self.grant else self.flow_gap)
        self.current = "D1-3 d"
        if self.methods.get("cimd") == "flow-passed" or self.methods.get("dcr") == "flow-passed":
            self.note("D1-3 d", "pass", "At least one advertised method completed a test-customer flow.",
                      methods=self.methods.copy())
        elif "D1-3 d" not in self.results:
            self.note("D1-3 d", "fail", "No advertised registration method completed a full flow.")
        self.page_cookie = self.grant.get("cookie", "")

    def check_refresh(self):
        self.current = "D1-3 g"
        if not self.grant or not self.grant.get("refresh"):
            self.skip("D1-3 g", "No refresh token was issued to a test customer.")
            return
        reply = self.refresh(self.grant)
        fields = reply.json()
        token = fields.get("access_token")
        bogus = secrets.token_urlsafe(24)
        self.remember(bogus)
        denied = self.refresh(self.grant, bogus)
        fresh = bool(isinstance(token, str) and token and token != self.grant["token"])
        works = fresh and self.own_record(self.payload(self.account({"token": token})), self.people[0])
        self.assert_row("D1-3 g", reply.status == 200 and works and denied.status == 400 and denied.error() == "invalid_grant",
                        "Refresh issued new usable access and rejected a made-up token.",
                        "Refresh or rejection did not meet the expected contract.",
                        rotated=bool(fields.get("refresh_token") and fields["refresh_token"] != self.grant["refresh"]))
        if works:
            self.grant.update(token=token, refresh=fields.get("refresh_token", self.grant["refresh"]),
                              expires=fields.get("expires_in"), issued=time.monotonic())

    def check_permissions(self):
        self.current = "D1-4 b"
        if self.grant:
            unsigned = list_value(self.list_tools().result(), "tools")
            signed = list_value(self.list_tools(token=self.grant["token"]).result(), "tools")
            self.assert_row("D1-4 b", bool(unsigned) and bool(signed) and tool_names(unsigned) == tool_names(signed),
                            "The signed and unsigned tool names matched.", "The signed and unsigned tool names differed.")
        else:
            self.skip("D1-4 b", "The signed comparison needs a test customer and token.")
        if (self.grant and len(self.people) == 2 and self.disposable and self.bench
                and self.selected & {"D1-4 c", "D1-5 d", "X-cross"}):
            self.current = "D1-4 c"
            self.other = self.flow(self.people[1], self.client_id)
            a, b = self.people
            if "D1-4 c" not in self.selected:
                return
            a_record = self.payload(self.account(self.grant))
            b_record = self.payload(self.account(self.other))
            wrong = self.account(self.grant, {self.config.get("identity_argument", "account_id"): b["id"]})
            returned = self.payload(wrong)
            explicit_refusal = wrong.status in (400, 401, 403) or wrong.result().get("isError") is True or (
                wrong.status == 200 and wrong.error() is not None)
            okay = self.own_record(a_record, a) and self.own_record(b_record, b) and not self.contains_record(returned, b)
            self.assert_row("D1-4 c", okay and (explicit_refusal or self.own_record(returned, a)),
                            "Both synthetic customers read their own records and the extra identity did not change access.",
                            "A synthetic identity check failed or returned the other customer's record.")
        else:
            self.other = {}
            self.skip("D1-4 c", "The test needs both synthetic customer sessions in the local fixture.", "fixture-only")

    def check_cookies(self):
        self.current = "D1-5 b"
        if not self.read_protected:
            self.skip("D1-5 b", "No protected read-only operation is available.")
        elif not self.site_cookie:
            self.skip("D1-5 b", "A test website cookie is needed.")
        else:
            website = self.call(self.read_protected, headers={"Cookie": self.site_cookie})
            page = self.call(self.read_protected, headers={"Cookie": self.page_cookie}) if self.page_cookie else Reply()
            if website.status != 401 or self.page_cookie and page.status != 401:
                self.note("D1-5 b", "fail", "A cookie alone reached a protected operation.")
            elif not self.page_cookie:
                self.skip("D1-5 b", "The website cookie was refused. A bench page session is needed for the second case.")
            else:
                self.note("D1-5 b", "pass", "Both cookie-only requests received 401.")

    def check_made_up_token(self):
        self.current = "D1-3 h"
        if not self.read_protected:
            self.skip("D1-3 h", "No protected read-only operation could be called.")
            return None
        token = secrets.token_urlsafe(32)
        self.remember(token)
        rejected = self.call(self.read_protected, token=token).status == 401
        if not rejected:
            self.note("D1-3 h", "fail", "The protected read accepted the made-up token or did not return 401.")
        return rejected

    def check_expiry(self, rejected):
        self.current = "D1-3 h"
        if not rejected:
            return
        if self.grant and self.bench and self.people:
            grant = self.flow(self.people[0], self.client_id)
            expires = grant.get("expires")
            if isinstance(expires, (int, float)) and not isinstance(expires, bool) and 0 < expires <= 120:
                self.delay(expires + 1)
                reply = self.account(grant)
                self.assert_row("D1-3 h", reply.status == 401,
                                "Both made-up and naturally expired tokens received 401.",
                                "An expired access token did not receive 401.")
                return
        self.skip("D1-3 h", "The made-up token was refused. No eligible short-lived token was available for the expiry case.",
                  "expiry-unavailable")

    def revoke(self, grant, token, hint):
        endpoint = self.issuer_endpoint("revocation_endpoint")
        if not endpoint or not token:
            return False
        reply = self.request("POST", endpoint, label="token revocation",
                             headers={"Content-Type": "application/x-www-form-urlencoded"},
                             body=urlencode({"token": token, "token_type_hint": hint,
                                             "client_id": grant["client"]}).encode())
        return reply.status in (200, 204)

    def check_withdrawal(self):
        self.current = "D1-3 i"
        if not self.grant or not self.args.withdraw:
            self.skip("D1-3 i", "A test grant and a withdrawal method are needed.")
            return
        grant = self.flow(self.people[0], self.client_id)
        if not self.own_record(self.payload(self.account(grant)), self.people[0]):
            self.skip("D1-3 i", "A fresh test grant could not read the account before withdrawal.")
            return
        method = self.args.withdraw
        if method == "connections":
            if not grant["cookie"]:
                self.skip("D1-3 i", "This sign-in method did not provide a page session for Connections.")
                return
            page = self.request("GET", self.issuer.rstrip("/") + "/connections", label="connections page",
                                headers={"Cookie": grant["cookie"]})
            page, cookie = self.browse(page, grant["cookie"])
            reply, _ = self.submit(page, "/connections", {"action": "disconnect",
                                   "client_id": grant["client"]}, cookie)
            revoked = reply.status in (200, 204)
        elif method == "revoke-endpoint":
            revoked = self.revoke(grant, grant["token"], "access_token")
        else:
            stdout_command(method[4:], json.dumps({"client_id": grant["client"], "address": self.address}) + "\n")
            revoked = True
        reply = self.account(grant)
        self.assert_row("D1-3 i", revoked and reply.status == 401,
                        "The next protected read after withdrawal received 401.",
                        "Withdrawal did not immediately end protected access.")

    def digest(self):
        if self.args.records_digest_cmd:
            return stdout_command(self.args.records_digest_cmd)
        reply = self.request("GET", self.origin + "/bench/digest", label="synthetic records digest",
                             headers={"X-Bench-Proof": proof(self.bench_key, self.address)})
        return reply.json().get("digest") if reply.status == 200 else None

    def check_write_guard(self):
        self.current = "D1-5 a"
        if not self.disposable or not self.bench or not self.protected or not self.working:
            self.skip("D1-5 a", "The effect probe needs a disposable synthetic fixture.", "fixture-only")
            return
        if not self.fixture and not self.args.records_digest_cmd:
            self.skip("D1-5 a", "Outside the suite the effect probe needs --records-digest-cmd.", "no-records-digest")
            return
        before = self.digest()
        if not before:
            self.skip("D1-5 a", "No synthetic records digest was available.")
            return
        names = [tool["name"] for tool in self.protected]
        statuses = [self.call(name).status for name in names]
        after = self.digest()
        self.assert_row("D1-5 a", all(value == 401 for value in statuses) and before == after,
                        "Every synthetic protected operation refused the request and the digest stayed equal.",
                        "A synthetic protected operation was not refused or the records digest changed.")

    def pace(self):
        # Outside the suite a real front door counts every call, so start from an empty window.
        # Both grants are renewed after the wait so token lifetime cannot decide the next check.
        self.delay(RATE_WINDOW_WAIT)
        if not self.grant or not self.other:
            return False
        a = self.flow(self.people[0], self.client_id)
        b = self.flow(self.people[1], self.client_id)
        if not a or not b:
            return False
        self.grant, self.other = a, b
        self.page_cookie = a["cookie"]
        return True

    def limits(self):
        source = self.args.limits or self.capabilities.get("limits")
        if isinstance(source, dict) and all(type(source.get(key)) is int and 30 <= source[key] <= 120
                                            for key in ("signed", "unsigned")):
            return source
        return None

    def check_rates(self):
        self.current = "D1-5 d"
        limits = self.limits()
        if not (self.disposable and self.bench and self.grant and self.other and self.public and limits):
            self.skip("D1-5 d", "Quota sampling needs the disposable fixture, two test grants and bounded fixture limits.",
                      "fixture-only" if not self.disposable else "missing-input")
            return
        if not self.fixture and not self.pace():
            self.skip("D1-5 d", "The synthetic test grants could not be renewed after waiting out a window.")
            return
        headers = {"X-Reach-Fixture-Rate": "1"}
        warm = [self.account(self.grant, headers=headers).status for _ in range(30)]
        self.delay(61)
        # Use fresh grants so the window compares quota behavior independently of token expiry.
        a = self.flow(self.people[0], self.client_id)
        b = self.flow(self.people[1], self.client_id)
        if not a or not b:
            self.skip("D1-5 d", "The synthetic test grants could not be renewed after the first window.")
            return
        self.grant, self.other = a, b
        self.page_cookie = a["cookie"]
        signed = []
        controls = []
        samples = limits["signed"] + limits["signed"] // 5
        for index in range(max(samples, limits["signed"] + 10)):
            if limits["signed"] <= index < limits["signed"] + 10:
                controls.append(self.account(b, headers=headers).status)
            if index < samples:
                signed.append(self.account(a, headers=headers))
        self.delay(61)
        unsigned = [self.call(self.public, headers=headers)
                    for _ in range(limits["unsigned"] + limits["unsigned"] // 5)]

        def quota(replies, limit):
            return (all(reply.status == 200 for reply in replies[:limit])
                    and all(reply.status == 429 and self.valid_retry_after(reply.headers.get("retry-after"))
                            for reply in replies[limit:]))

        self.assert_row("D1-5 d", warm == [200] * 30 and controls == [200] * 10
                        and quota(signed, limits["signed"]) and quota(unsigned, limits["unsigned"]),
                        "Both synthetic limits and Retry-After matched, and B retained access.",
                        "A quota boundary, Retry-After, or independent control did not match.")

    @staticmethod
    def valid_retry_after(value):
        if not isinstance(value, str):
            return False
        if re.fullmatch(r"[0-9]+", value):
            return True
        from email.utils import parsedate_to_datetime
        try:
            return parsedate_to_datetime(value).tzinfo is not None
        except (TypeError, ValueError, OverflowError):
            return False

    def check_metadata_extra(self):
        self.current = "X-meta"
        advertised = ("code" in list_value(self.metadata, "response_types_supported")
                      and "refresh_token" in list_value(self.metadata, "grant_types_supported"))
        if not advertised:
            self.note("X-meta", "fail", "Code response or refresh grant metadata was missing.")
        elif self.grant:
            self.note("X-meta", "pass", "Code and refresh were advertised and the form exchange returned a token.")
        else:
            self.skip("X-meta", "Metadata was present. A test grant is needed to prove the form exchange.")

    def check_rotation(self):
        self.current = "X-refresh"
        if not self.grant or not self.vendor_clients or self.args.signin == "browser":
            self.skip("X-refresh", "Maker-callback rotation needs the synthetic registered clients.")
            return
        outcomes = {}
        for host, client in self.vendor_clients.items():
            grant = self.flow(self.people[0], client, callback=CALLBACKS[host]) if client else {}
            if not grant.get("refresh"):
                outcomes[host] = "unavailable"
                continue
            reply = self.refresh(grant)
            refresh = reply.json().get("refresh_token")
            if reply.status != 200:
                outcomes[host] = "unavailable"
            else:
                outcomes[host] = "rotated" if refresh and refresh != grant["refresh"] else "stable"
        expected = {"claude.ai": "rotated", "oauth-redirect.googleusercontent.com": "stable"}
        match = all(outcomes.get(host) == value for host, value in expected.items())
        self.note("X-refresh", "record", "Recorded rotation by maker callback host.", by_host=outcomes,
                  gap=None if match else "rotation-policy-differed")

    def check_revoke_extra(self):
        self.current = "X-revoke"
        if not self.issuer_endpoint("revocation_endpoint"):
            self.note("X-revoke", "record", "No usable revocation endpoint was advertised.", gap="not-advertised")
        elif not self.grant or not self.bench:
            self.note("X-revoke", "record", "A revocation endpoint was advertised.", gap="flow-not-run")
        else:
            grant = self.flow(self.people[0], self.client_id)
            if not grant.get("refresh") or not self.own_record(self.payload(self.account(grant)), self.people[0]):
                self.skip("X-revoke", "A fresh test refresh token is needed.")
                return
            revoked = self.revoke(grant, grant["refresh"], "refresh_token")
            next_access = self.account(grant)
            next_refresh = self.refresh(grant)
            self.assert_row("X-revoke", revoked and next_access.status == 401
                            and next_refresh.status == 400 and next_refresh.error() == "invalid_grant",
                            "Revoking the refresh token immediately ended access and refresh.",
                            "The refresh-token revocation probe did not end access and refresh.")

    def check_issuer_extra(self):
        self.current = "X-iss"
        if self.metadata.get("authorization_response_iss_parameter_supported") is not True:
            self.note("X-iss", "record", "Authorization response issuer was not advertised.")
        elif not self.grant or self.args.signin == "browser":
            self.skip("X-iss", "A form-driven test grant is needed for the success and denial callbacks.")
        else:
            denial = self.flow(self.people[0], self.client_id, action="deny")
            self.assert_row("X-iss", self.grant["issuer_ok"] and denial.get("denied") and denial.get("issuer_ok"),
                            "Both callback outcomes identified the issuer.",
                            "Success or denial omitted or changed the advertised issuer.")

    def check_negative(self):
        self.current = "X-neg"
        if not self.bench or not self.grant or not self.disposable or "exchange" not in self.grant:
            self.skip("X-neg", "Negative OAuth cases need a completed disposable fixture flow.", "fixture-only")
            return
        callback = self.setup_callback()
        query, _ = self.authorization_query(self.client_id, callback)
        missing = {key: value for key, value in query.items() if not key.startswith("code_challenge")}
        plain = {**query, "code_challenge_method": "plain"}
        wrong = {**query, "redirect_uri": callback + "-unregistered"}
        probes = [self.get_authorization(candidate) for candidate in (missing, plain, wrong)]
        iss_advertised = self.metadata.get("authorization_response_iss_parameter_supported") is True

        def local_refusal(reply):
            return 400 <= reply.status < 500 and not reply.headers.get("location")

        def error_redirect(reply):
            # Design B4, X-neg: only the wrong return address must not redirect. A proof-key
            # refusal may go back to the registered address with an error and no code.
            if not 300 <= reply.status < 400:
                return False
            location = reply.headers.get("location", "")
            # A browser parses a backslash as a path separator, so Python's host is not the
            # browser's. Any backslash, userinfo or fragment is not the registered address.
            if "\\" in location or "#" in location:
                return False
            try:
                sent, back = urlsplit(callback), address_parts(location)
            except (InputError, ValueError):
                return False
            same = (back.scheme, back.netloc, back.path) == (sent.scheme, sent.netloc, sent.path)
            fields = parse_qs(back.query, keep_blank_values=True)
            return (same and fields.get("error") == ["invalid_request"] and "code" not in fields
                    and (not iss_advertised or fields.get("iss") == [self.issuer]))

        refused = (all(local_refusal(reply) or error_redirect(reply) for reply in probes[:2])
                   and local_refusal(probes[2]))
        replay = self.token_post(self.grant["exchange"])
        if self.issuer_endpoint("registration_endpoint") and self.args.allow_register:
            endpoint = self.issuer_endpoint("registration_endpoint")
            reply = self.request("POST", endpoint, label="ineligible registration URI", timeout=OAUTH_TIMEOUT,
                                 headers={"Content-Type": "application/json"},
                                 body=json.dumps({"redirect_uris": ["javascript:0"],
                                                  "token_endpoint_auth_method": "none"}).encode())
            bad_uri_denied = 400 <= reply.status < 500
        else:
            bad_uri_denied = None
        if refused and replay.status == 400 and replay.error() == "invalid_grant" and bad_uri_denied is None:
            self.skip("X-neg", "Four negative cases passed. The registration rejection needs enabled DCR.")
        else:
            self.assert_row("X-neg", refused and replay.status == 400 and replay.error() == "invalid_grant"
                            and bad_uri_denied is True,
                            "The five synthetic negative authorization cases were refused.",
                            "One or more synthetic negative authorization cases were accepted.")

    def check_concurrency(self):
        self.current = "X-conc"
        if not self.disposable or not self.bench or not self.working or not self.public:
            self.skip("X-conc", "Parallel clients require the disposable fixture and an open read.", "fixture-only")
            return
        if not self.fixture:
            self.pace()

        legacy = [name for name in self.working if name != MODERN]
        name = max(legacy or self.working, key=REVISIONS.get)

        def client(_):
            dialect = self.initialize(name)
            return (dialect is not None and bool(list_value(self.list_tools(dialect).result(), "tools"))
                    and bool(self.payload(self.call(self.public, dial=dialect))))

        with ThreadPoolExecutor(max_workers=20) as executor:
            results = list(executor.map(client, range(20)))
        self.assert_row("X-conc", all(results), "Twenty parallel synthetic clients initialized, listed and called.",
                        "At least one synthetic client failed its initialize, list or call.")

    def check_cross(self):
        self.current = "X-cross"
        if not self.disposable or not self.grant or not self.other:
            self.skip("X-cross", "Parallel isolation needs two synthetic fixture grants.", "fixture-only")
            return
        limits = self.limits()
        if not self.fixture and not limits:
            self.skip("X-cross", "Paced reads outside the suite need bounded limits.")
            return
        # Outside the suite each customer stays five reads under its quota in every window.
        batch = 100 if self.fixture else limits["signed"] - 5

        def reads(grant, person, other, count):
            okay = True
            for _ in range(count):
                payload = self.payload(self.account(grant))
                okay &= self.own_record(payload, person) and not self.contains_record(payload, other)
            return okay

        a, b = self.people
        passed = True
        done = 0
        while done < 100:
            if not self.fixture and not self.pace():
                self.skip("X-cross", "The synthetic test grants could not be renewed after waiting out a window.")
                return
            count = min(batch, 100 - done)
            with ThreadPoolExecutor(max_workers=2) as executor:
                jobs = [executor.submit(reads, self.grant, a, b, count),
                        executor.submit(reads, self.other, b, a, count)]
                passed &= all(job.result() for job in jobs)
            done += count
        self.assert_row("X-cross", passed, "Both synthetic customers completed 100 isolated reads.",
                        "A parallel synthetic read failed or crossed customer records.")

    def check_switch(self):
        self.current = "X-switch"
        if not self.disposable or not self.grant or not self.page_cookie or len(self.people) != 2:
            self.skip("X-switch", "Switching needs a synthetic page session and two customers.", "fixture-only")
            return
        a, b = self.people
        switched = self.flow(b, self.client_id, action="switch", cookie=self.page_cookie)
        now_b = self.own_record(self.payload(self.account(switched)), b)
        still_a = self.own_record(self.payload(self.account(self.grant)), a)
        self.assert_row("X-switch", now_b and still_a,
                        "Switching issued B access and preserved A's previous grant.",
                        "The new or previous grant served the wrong account or failed.")

    def cleanup(self):
        self.current = "cleanup"
        for uri, token in self.registrations:
            if not uri or not token or not self.bench:
                self.left_registrations += 1
                continue
            # Management credentials are only sent back to their own authorization origin.
            try:
                parts = address_parts(uri, self.args.allowed_hosts)
                if (origin(uri) != origin(self.issuer)
                        or not parts.path.startswith(self.issuer_path("/"))):
                    self.left_registrations += 1
                    continue
            except InputError:
                self.left_registrations += 1
                continue
            try:
                reply = self.request("DELETE", uri, label="registration cleanup", timeout=OAUTH_TIMEOUT,
                                     headers={"Authorization": f"Bearer {token}"})
                if reply.status in (200, 204):
                    continue
            except RequestTimeout:
                pass
            self.left_registrations += 1
        if self.client_document:
            self.client_document.shutdown()
            self.client_document.server_close()
        if self.callback:
            self.callback.close()

    def run(self):
        self.left_registrations = 0
        if ((self.bench and urlsplit(self.address).hostname != "127.0.0.1")
                or (not self.bench and (self.args.allow_register or self.args.only and self.selected & BENCH_ONLY))):
            for check in self.selected:
                self.skip(check, "Bench mode and its marker are both required.", "safety-refusal")
            return 4
        try:
            if self.bench and not self.marker():
                for check in self.selected:
                    self.skip(check, "A matching bench marker was unavailable.", "safety-refusal")
                return 4
            self.transport()
            self.protocol_probes()
            self.mcp_basics()
            if self.selected & DISCOVERY or self.bench and self.selected & (AUTH | {"D1-3 h"}):
                self.oauth_discovery()
            if not self.reached:
                return 3
            if "D1-3 d" in self.selected or self.bench and self.selected & (AUTH | {"D1-3 h", "D1-3 e"}):
                self.registration()
            rejected = self.check_made_up_token() if self.selected & {"D1-3 h", "X-secrets"} else None
            if self.bench and self.selected & (AUTH | {"D1-3 h", "D1-3 d", "D1-3 e"}):
                self.authorize_customers()
            if "D1-3 g" in self.selected:
                self.check_refresh()
            if self.selected & {"D1-4 b", "D1-4 c", "D1-5 d", "X-cross"}:
                self.check_permissions()
            operations = (
                ("D1-5 b", self.check_cookies), ("D1-5 a", self.check_write_guard),
                ("X-meta", self.check_metadata_extra), ("X-refresh", self.check_rotation),
                ("X-iss", self.check_issuer_extra), ("X-neg", self.check_negative),
                ("X-conc", self.check_concurrency), ("X-cross", self.check_cross),
                ("X-switch", self.check_switch), ("D1-5 d", self.check_rates),
            )
            for check, operation in operations:
                if check in self.selected:
                    operation()
            if "D1-3 i" in self.selected:
                self.check_withdrawal()
            if "X-revoke" in self.selected:
                self.check_revoke_extra()
            if "D1-3 h" in self.selected:
                self.check_expiry(rejected)
            self.current = "D1-3 e"
            if self.timings:
                self.assert_row("D1-3 e", all(elapsed < OAUTH_TIMEOUT for _, elapsed in self.timings),
                                "Each sampled discovery, registration and token request met the ten-second bound.",
                                "A sampled discovery, registration or token request exceeded ten seconds.",
                                samples=[{"probe": label, "seconds": round(value, 4)} for label, value in self.timings])
            else:
                self.skip("D1-3 e", "No discovery, registration or exchange timing was available.")
        except Limited:
            self.note(self.current, "fail", "The live endpoint returned 429. The run stopped immediately.")
            return 1
        except RequestBudget:
            self.note(self.current, "fail", "The live run reached its 60-request safety limit.", gap="request-budget")
            return 1
        except RequestTimeout:
            incomplete = self.selected - self.results.keys()
            if self.results.get(self.current, {}).get("status") != "fail":
                incomplete.add(self.current)
            for check in incomplete:
                self.skip(check, "Could not decide. A request timed out and the source of the delay is unknown.",
                          "request-timeout")
            if not self.reached:
                return 3
        except WireError:
            self.note(self.current, "error", "A configured local command failed.")
            return 2
        finally:
            self.cleanup()
        for check in self.selected - self.results.keys() - {"X-secrets"}:
            self.skip(check, "The run lacked a prerequisite for this check.")
        if "X-secrets" in self.selected and (self.leak or "X-secrets" not in self.results):
            self.assert_row("X-secrets", not self.leak, "Evidence retains structural transcripts with secret values redacted.",
                            "An error echoed a run secret. The value was excluded from all retained output.")
        if any(row["status"] in ("fail", "error") and row["required"] for row in self.results.values()):
            return 1
        if any(row["status"] == "skip" and row["required"] for row in self.results.values()):
            return 5
        return 0

    def safe_json(self, value):
        raw = json.dumps(value, indent=2, ensure_ascii=True) + "\n"
        # Structural transcripts already omit all remote-provided values. This is a final
        # backstop for an operator-supplied address or any newly added report field.
        for secret in sorted(self.known, key=len, reverse=True):
            if len(secret) < 6:
                continue
            for form in secret_forms(secret):
                raw = raw.replace(form, "<redacted>")
        return raw

    def report(self, code):
        for check in self.selected - self.results.keys():
            self.skip(check, "The check was not reached.", "not-run")
        rows = [self.results[check] for check in CHECKS if check in self.results]
        report = {
            "level": "script", "address": self.address, "time": datetime.now(timezone.utc).isoformat(),
            "script_version": VERSION, "mode": self.args.mode, "profile": self.args.profile,
            "dialects": self.args.dialects, "registration_methods_tried": self.methods,
            "registrations_left": self.left_registrations, "exit_code": code, "checks": rows,
            "skipped": [{"id": row["id"], "reason": row["message"]} for row in rows if row["status"] == "skip"],
        }
        directory = Path(self.args.out)
        evidence = directory / "evidence"
        evidence.mkdir(parents=True, exist_ok=True)
        for name in list(self.selected) + [key for key in ("safety", "cleanup") if key in self.evidence]:
            (evidence / (name.replace(" ", "-") + ".json")).write_text(
                self.safe_json({"level": "script", "check": name, "transcript": self.evidence.get(name, [])}),
                encoding="utf-8")
        (directory / "report.json").write_text(self.safe_json(report), encoding="utf-8")
        for row in rows:
            print(f"{row['id']} {row['status']} {row['message']}")
        if code == 4:
            print("Safety refusal. Bench mode and a matching marker are required.")
        if self.left_registrations:
            print(f"Registrations left: {self.left_registrations} (identifiers redacted).")
        print(f"Exit {code}. Skipped {len(report['skipped'])} check(s).")


class Parser(argparse.ArgumentParser):
    def error(self, _):
        raise InputError


def read_customers(path, signin):
    if not path:
        return {}
    filename = Path(path)
    with filename.open("r", encoding="utf-8") as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) != 0o600 or metadata.st_size > 65536:
            raise InputError
        if any((parent / ".git").exists() for parent in filename.resolve().parents):
            raise InputError
        config = json.load(source)
    if not isinstance(config, dict) or not isinstance(config.get("customers"), list):
        raise InputError
    customers = config["customers"]
    if len(customers) != 2 or any(
        not isinstance(person, dict) or not isinstance(person.get("expected"), dict) or not person["expected"]
        or any(not isinstance(person.get(key), str) or not person[key] for key in ("username", "id"))
        or signin == "form" and (not isinstance(person.get("password"), str) or not person["password"])
        for person in customers
    ):
        raise InputError
    if customers[0]["id"] == customers[1]["id"] or customers[0]["expected"] == customers[1]["expected"]:
        raise InputError
    for field_name in ("account_tool", "identity_argument"):
        if field_name in config and (not isinstance(config[field_name], str) or not config[field_name]):
            raise InputError
    return config


def arguments(argv):
    parser = Parser(description=__doc__)
    parser.add_argument("address", metavar="ADDRESS")
    parser.add_argument("--allow-host", action="append", default=[])
    parser.add_argument("--resolve", action="append", default=[], metavar="HOST:IP")
    parser.add_argument("--mode", choices=("live", "bench"), default="live")
    parser.add_argument("--bench-token-env")
    parser.add_argument("--customers-file")
    parser.add_argument("--signin", choices=("form", "code", "browser"), default="form")
    parser.add_argument("--code-cmd")
    parser.add_argument("--registration", choices=("auto", "cimd", "dcr", "client-id"), default="auto")
    parser.add_argument("--client-id-url")
    parser.add_argument("--client-id")
    parser.add_argument("--allow-register", action="store_true")
    parser.add_argument("--withdraw")
    parser.add_argument("--records-digest-cmd")
    parser.add_argument("--site-cookie-env")
    parser.add_argument("--limits")
    parser.add_argument("--idle-probe", action="store_true")
    parser.add_argument("--dialects", default=",".join(REVISIONS))
    parser.add_argument("--profile", choices=("prd", "starter"), default="prd")
    parser.add_argument("--only")
    parser.add_argument("--out", default="reach-report")
    parser.add_argument("--ca-file")
    parser.add_argument("--contact")
    args = parser.parse_args(argv)
    if any(not hostname(host) for host in args.allow_host):
        raise InputError
    approved = re.split(r"[,\s]+", os.environ.get("REACH_ALLOWED_HOSTS", "").strip())
    args.allowed_hosts = set(args.allow_host).intersection(approved)
    resolved = {}
    for item in args.resolve:
        host, separator, ip = item.partition(":")
        if not separator or host not in args.allow_host or host in resolved or "%" in ip:
            raise InputError
        resolved[host] = str(ipaddress.ip_address(ip))
        if host == "127.0.0.1" and resolved[host] != host:
            raise InputError
    args.resolve = resolved
    if address_parts(args.address, args.allowed_hosts).query:
        raise InputError
    if args.client_id_url and address_parts(args.client_id_url, args.allowed_hosts).query:
        raise InputError
    args.customers = read_customers(args.customers_file, args.signin)
    if args.signin == "code" and not args.code_cmd:
        raise InputError
    if args.registration == "client-id" and not args.client_id:
        raise InputError
    if args.withdraw and not (args.withdraw in ("connections", "revoke-endpoint")
                              or args.withdraw.startswith("cmd:") and args.withdraw[4:].strip()):
        raise InputError
    for label in (args.bench_token_env, args.site_cookie_env):
        if label and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", label):
            raise InputError
    args.dialects = list(dict.fromkeys(args.dialects.split(",")))
    if any(name not in REVISIONS for name in args.dialects):
        raise InputError
    if args.only:
        aliases = {check.replace(" ", ""): check for check in CHECKS}
        chosen = [name.strip().replace(" ", "") for name in args.only.split(",")]
        if any(name not in aliases for name in chosen):
            raise InputError
        args.only = {aliases[name] for name in chosen}
    if args.limits:
        match = re.fullmatch(r"signed=([1-9][0-9]*),unsigned=([1-9][0-9]*)", args.limits)
        if not match:
            raise InputError
        args.limits = dict(zip(("signed", "unsigned"), map(int, match.groups())))
    if args.contact and (not args.contact.isascii() or not args.contact.isprintable()):
        raise InputError
    return args


def main(argv=None, *, fixture=False, clock=time.monotonic, sleep=time.sleep):
    try:
        args = arguments(argv)
        runner = Runner(args, fixture, clock=clock, sleep=sleep)
        code = runner.run()
        runner.report(code)
        return code
    except (InputError, OSError, ValueError, TypeError, UnicodeError):
        print("Bad arguments or unreadable input or output.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
