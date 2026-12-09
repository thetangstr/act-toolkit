"""Streamable HTTP transport for the ACT desk's MCP tools."""

import importlib
import json
import logging
import re
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import date, datetime
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from inspect import signature
from threading import Lock
from time import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from actdesk.adapter import AdapterError
from actdesk.desk import Desk, adapter_refusal, with_reference
from actdesk.identity import BearerFileIdentity, Guests
from actdesk.journal import Journal
from actdesk.notify import JournalSMS, Notifier
from actdesk.poppy_session import PoppySessions, Refused
from actdesk.settings import SettingsError, _loopback
from actdesk.webmcp import page_script


_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
_TOOL_HEARTBEAT_SECONDS = 10
_CORS_HEADERS = "Content-Type, Accept, MCP-Protocol-Version"
_IMPORT_LOCK = Lock()
_IDENTITY_LOCK = Lock()
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
logger = logging.getLogger(__name__)


def _spec(description, required=(), *, read_only, annotations=None, **properties):
    schema = {name: kind if isinstance(kind, dict) else {"type": kind} for name, kind in properties.items()}
    hints = {"readOnlyHint": read_only, "openWorldHint": False, **(annotations or {})}
    return {"description": description, "annotations": hints, "inputSchema": {
        "type": "object", "required": list(required), "additionalProperties": False, "properties": schema,
    }}


_CATALOG_NAME = "Use the catalog ID or an exact name (case-insensitive)."
_OPTIONAL_SELECTOR = {"type": ["string", "null"], "description": _CATALOG_NAME}
_TOOLS = {
    "offerings": _spec("Show the business, services, prices, and policies.", read_only=True),
    "availability": _spec(
        "Find open times on up to seven local dates in YYYY-MM-DD format.",
        ("service", "day_from", "day_to"), read_only=True, service={"type": "string", "description": _CATALOG_NAME},
        day_from="string", day_to="string", staff=_OPTIONAL_SELECTOR,
    ),
    "my_bookings": _spec("List the customer's live bookings.", read_only=True),
    "quote": _spec(
        "Quote a booking, change, or cancellation. Show the ask and exact terms before getting the customer's yes.",
        read_only=True, kind="string", service=_OPTIONAL_SELECTOR, start=["string", "null"], staff=_OPTIONAL_SELECTOR,
        party="integer", reference=["string", "null"],
    ),
    "confirm": _spec(
        "Relay the customer's answer to the exact terms of a quote. Use exactly yes or no.",
        ("approval_id", "answer"), approval_id="string", answer={"type": "string", "enum": ["yes", "no"]},
        approved_by={"type": "string", "enum": ["person", "agent", "user"],
                     "description": "Who gave this answer: the customer (person; Poppy says user) or their assistant."},
        read_only=False, annotations={"destructiveHint": True, "idempotentHint": True},
    ),
    "status": _spec("Read the customer's booking by reference.", ("reference",), read_only=True, reference="string"),
}
_GUEST_TOOLS = {
    "claim_start": _spec(
        "Text a 6-digit code to the customer's phone to link their existing bookings to this assistant.",
        ("phone",), read_only=False, annotations={"destructiveHint": False}, phone="string",
    ),
    "claim_finish": _spec(
        "Link the customer's bookings with the code they received. Ask the customer for the code. "
        "Set sign_out_others to true to unlink every other assistant or browser from this customer.",
        ("phone", "code"), read_only=False, annotations={"destructiveHint": True}, phone="string", code="string",
        sign_out_others="boolean",
    ),
}
_CONTACT = {key: {"type": "string", "description": "For a new customer: their name, plus a phone or email."}
            for key in ("name", "phone", "email")}
_NEEDS_REFERENCE = {"quote", "confirm", "my_bookings", "status", *_GUEST_TOOLS}
_TYPES = {
    "string": (str,), "integer": (int,), "null": (type(None),), "boolean": (bool,),
    "object": (dict,), "array": (list,), "number": (int, float),
}


_SOURCES = {"front_door": "ACT-Customer-Ref", "poppy": "Poppy-Session", "token": "Authorization",
            "cookie": "ACT-Visitor"}


def caller_kind(headers):
    """Name the source of a screened request's customer reference: front_door, poppy, token, cookie, or None."""
    for kind, name in _SOURCES.items():
        if name in headers:
            return kind
    return None


def public_origin(settings, port):
    """The desk's origin, lowercase and without port 443: its Poppy identifier (spec 3.2), or None when it
    listens on every interface and has no public_url, since it has no address to name."""
    host = settings.listen["host"]
    if settings.public_url is None and host in ("", "0.0.0.0", "::"):
        return None
    url = urlsplit(settings.public_url or f"http://{host}:{port}")
    domain = url.netloc.lower().removesuffix(":443") if url.scheme == "https" else url.netloc.lower()
    return f"{url.scheme}://{domain}"


class _Refused(Exception):
    def __init__(self, reason, message, **extra):
        super().__init__(reason)
        self.payload = {"status": "refused", "reason": reason, "message": message, **extra}


def load_module(name, directory):
    with _IMPORT_LOCK:
        if directory is None:
            return importlib.import_module(name)
        sys.path.insert(0, directory)
        try:
            return importlib.import_module(name)
        finally:
            sys.path.pop(0)


def _valid_arguments(schema, args):
    properties = schema.get("properties", {})
    if (not set(schema.get("required", ())) <= args.keys()
            or (schema.get("additionalProperties") is False and not args.keys() <= properties.keys())):
        return False
    for key, value in args.items():
        rule = properties.get(key, {})
        kinds = rule.get("type", ())
        if isinstance(kinds, str):
            kinds = [kinds]
        if kinds and not any(type(value) in _TYPES.get(kind, ()) for kind in kinds):
            return False
        if "enum" in rule and value not in rule["enum"]:
            return False
    return True


def _validate_dates(name, args):
    try:
        if name == "availability":
            lower, upper = (date.fromisoformat(args[key]) for key in ("day_from", "day_to"))
            if lower > upper:
                raise ValueError
        if name == "quote" and args.get("start") is not None:
            if datetime.fromisoformat(args["start"]).utcoffset() is None:
                raise ValueError
    except ValueError:
        raise _BadToolCall from None


def _extension_view(desk):
    def forward(name):
        return lambda *args, **kwargs: getattr(desk, name)(*args, **kwargs)

    names = ("offerings", "availability", "my_bookings", "status", "quote")
    return SimpleNamespace(**{name: forward(name) for name in names})


class _DeskHTTP(ThreadingHTTPServer):
    def __init__(self, settings, adapter, clock, extension):
        self.settings, self.adapter, self.clock, self.extension = settings, adapter, clock, extension
        self.journal, self.purged, self.purge_lock = Journal(settings.state_dir, clock), float("-inf"), Lock()
        self.purge()
        self.identity = BearerFileIdentity(settings.identity_path) if settings.identity_path else None
        self.notifier = Notifier(settings, getattr(extension, "send_sms", None) or JournalSMS(self.journal))
        self.guests = Guests(self.journal, adapter, enabled=settings.identity["kind"] == "guest",
                             secret=settings.front_door_secret, send=self.notifier.text, clock=clock,
                             business_name=settings.business_name, limits=settings.identity)
        try:  # without `ignoring`, one quote with a customer's number would make it ambiguous, blocking their claims
            if self.guests.enabled and settings.customers == "create":
                signature(getattr(adapter, "find_customer_by_phone", None)).bind("", ignoring=())
        except (TypeError, ValueError):
            raise SettingsError("A guest desk with customers: create needs the adapter's "
                                "find_customer_by_phone(phone, ignoring=())") from None
        names = (settings.listen["host"], urlsplit(settings.public_url or "http://localhost").hostname)
        if self.guests.enabled and not hasattr(extension, "send_sms") and not all(map(_loopback, names)):
            raise ValueError("The shipped text stub writes codes and phone numbers to the journal's outbox, for testing "
                             "only. Keep listen.host and public_url on loopback, or define send_sms in extensions.")
        super().__init__((settings.listen["host"], settings.listen_port), _Handler)
        hosts = (self.server_address[0], settings.listen["host"])
        self.origins = {f"http://{host}:{self.server_port}" for host in hosts}
        self.secure_cookie = not _loopback(settings.listen["host"]) or (settings.public_url or "").startswith("https:")
        agents, public = settings.identity.get("poppy_agents", []), public_origin(settings, self.server_port)
        if self.guests.enabled and agents and public:
            self.guests.sessions = PoppySessions(agents, public, clock)

    def purge(self):
        """Apply the retention rule once at start, then at most once an hour from the request path.
        A failed purge is logged, doesn't count as the hour's purge, and doesn't stop the call."""
        if not self.purge_lock.acquire(blocking=False):
            return  # another request is purging
        try:
            if (now := self.clock()) >= self.purged + 3600:
                self.journal.purge(now)
                self.purged = now
        except Exception:
            logger.exception("Journal purge failed")
        finally:
            self.purge_lock.release()

    def caller(self, headers, origin=None, method="POST"):
        """Return the caller's identity (None to refuse, or an ID of None for a guest without a reference)
        and the visitor cookie to set, if any."""
        door, cookie = self.guests.screen(headers, method), None
        if not door and caller_kind(headers) is None and self.guests.enabled and origin in self.settings.allowed_origins:
            cookie = self.guests.visitor(headers, origin, secure=self.secure_cookie)
        kind = caller_kind(headers)
        if kind in ("front_door", "poppy", "cookie"):
            ref = self.guests.reference(kind, headers[_SOURCES[kind]])
            return {"id": ref, "ref": ref, "name": "", "email": "", "phone": ""}, cookie
        if kind == "token" and self.identity is not None:
            return self.identity.resolve(headers), None
        return ({"id": None} if kind is None and self.guests.enabled else None), None

    def guest(self, identity, create, contact):
        with _IDENTITY_LOCK:
            if (customer := self.guests.customer(identity["ref"])) or not create:
                return customer
            if self.settings.customers != "create":
                raise _Refused("claim_required", "Link the customer first: call claim_start with their phone number.")
            details = {key: contact.get(key, "").strip() for key in ("name", "email", "phone")}
            invalid = _Refused("contact_required", "Give the customer's name, plus a valid phone number or email.")
            if not details["name"] or not (details["email"] or details["phone"]) or (
                    details["email"] and not _EMAIL.fullmatch(details["email"])):
                raise invalid
            if wait := self.guests.enrol(identity["ref"]):
                raise _Refused("rate_limited", f"Too many new customers right now. Try again in {wait} s.",
                               retry_after=wait)
            try:  # never looked up first, so the answer is the same whether or not the contact is a customer's
                try:
                    customer = self.adapter.create_customer(details)
                except AdapterError as error:  # Easy!Appointments, for one, refuses an email already in use,
                    if error.code not in ("rejected", "conflict") or not details["email"]:
                        raise  # so retry with an address the desk owns; guest desks send no email
                    customer = self.adapter.create_customer(
                        {**details, "email": f"guest-{secrets.token_hex(8)}@guest.invalid"})
            except AdapterError as error:
                if error.code not in ("rejected", "conflict"):
                    raise
                raise invalid from None
            self.guests.bind(identity["ref"], customer)
            return self.guests.customer(identity["ref"])  # a claim that finished meanwhile keeps its binding

    def step_up(self, identity, caller, name, args):
        """A Poppy or cookie reference changes or cancels only through a binding a claim verified.

        Reads only the journal, before any booking-system call. A reference with no binding keeps its answer."""
        if caller not in ("poppy", "cookie") or name not in ("quote", "confirm") or args.get("answer") == "no":
            return
        with self.journal.transaction() as db:
            row = db.execute("SELECT customer_json, verified FROM guests WHERE ref = ?", (identity["ref"],)).fetchone()
            if row is None or row["verified"]:
                return
            customer = str(json.loads(row["customer_json"])["id"])
            kind = args.get("kind", "book")
            if name == "confirm":  # this customer's own quote only, so other approval IDs answer as before
                kind = (db.execute("SELECT kind FROM approvals WHERE id = ? AND customer = ?",
                                   (args["approval_id"], customer)).fetchone() or {"kind": None})["kind"]
            if kind not in ("change", "cancel"):
                return
            refusal = self._claim_required(db, customer, caller)
        raise refusal

    def linked(self, identity, caller, customer_id, kind, db):
        """Confirm's last check of a guest's link, inside its write lock and the transaction that takes the approval,
        so a reset or a revoke that lands after step_up can't let the write through. Returns a refusal, or None."""
        if "ref" not in identity:
            return None
        row = db.execute("SELECT customer_json, verified FROM guests WHERE ref = ?", (identity["ref"],)).fetchone()
        if row is None or str(json.loads(row["customer_json"])["id"]) != str(customer_id):
            return {"status": "refused", "reason": "not_yours"}
        if caller in ("poppy", "cookie") and kind in ("change", "cancel") and not row["verified"]:
            return self._claim_required(db, str(customer_id), caller).payload
        return None

    def _claim_required(self, db, customer, caller):
        self.journal.append_event(customer, "refused", None, {"reason": "claim_required", "caller": caller}, db=db)
        return _Refused("claim_required", "Before changing or cancelling a booking, confirm the customer's phone: "
                                          "call claim_start, then claim_finish with the code.")

    def customer(self, identity, create=False, *, confirm=False, contact=None):
        if identity["id"] is None:
            return None
        if "ref" in identity:
            return self.guest(identity, create, contact or {})
        alias = identity["id"]
        scope = getattr(self.adapter, "customer_scope", "")
        contact = sha256(json.dumps([scope, identity["email"], identity["phone"]]).encode()).hexdigest()
        with _IDENTITY_LOCK:
            native_id = self.journal.customer_id(alias, contact)
            if not native_id:
                customer = self.guests.find(self.adapter.find_customer, identity)
                if create and customer is None:
                    customer = self.adapter.create_customer(identity)
                if customer is None:
                    return None
                native_id = customer["id"]
                self.journal.remember_customer(alias, contact, native_id)
        verify = getattr(self.adapter, "customer_matches", None)
        if confirm and verify is not None and not verify(native_id, identity):
            self.journal.forget_customer(alias, contact, native_id)
            return None
        return {**identity, "id": native_id}

    def poppy(self):
        """The signed-out Poppy 1.0 discovery file (personalagentprotocol.org/docs/1.0/spec, section 3)."""
        if (origin := public_origin(self.settings, self.server_port)) is None:
            return None
        name = self.settings.business_name
        return {"protocol_version": "1.0", "organization": {"name": name, "domain": origin.partition("://")[2]},
                "apis": [{"type": "mcp", "url": f"{origin}/mcp",
                          "description": f"Book, change, or cancel appointments with {name}."}]}

    def tools(self, on_write=None, caller="token"):
        desk = Desk(self.adapter, self.settings, self.journal, self.clock, getattr(self.extension, "terms_hook", None),
                    on_write=on_write, confirm_customer=lambda identity: self.customer(identity, confirm=True),
                    confirm_link=lambda identity, customer_id, kind, db: self.linked(identity, caller, customer_id,
                                                                                     kind, db),
                    caller=caller)
        tools = {name: ({"name": name, **spec}, getattr(desk, name)) for name, spec in _TOOLS.items()}
        if self.settings.customers == "create":
            tools["quote"][0]["annotations"] = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
        if self.guests.enabled:
            quote = tools["quote"][0]
            quote["inputSchema"] = {**quote["inputSchema"], "properties": {**quote["inputSchema"]["properties"], **_CONTACT}}
            tools |= {name: ({"name": name, **spec}, getattr(self.guests, name)) for name, spec in _GUEST_TOOLS.items()}
        if self.extension is not None:
            for entry in self.extension.register(_extension_view(desk)):
                spec = dict(entry)
                handler, name = spec.pop("handler"), spec["name"]
                if not isinstance(name, str) or name in tools or not callable(handler):
                    raise ValueError("Invalid or duplicate extension tool")
                tools[name] = (spec, handler)
        return tools


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def end_headers(self):
        origin = getattr(self, "headers", None) and self.headers.get("Origin")
        if origin in self.server.settings.allowed_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        if getattr(self, "cookie", None):
            self.send_header("Set-Cookie", self.cookie)
        super().end_headers()

    def reply(self, status, body=None, **headers):
        payload = b"" if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Length", str(len(payload)))
        if body is not None:
            self.send_header("Content-Type", "application/json")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def error(self, request_id, code, message, status=200):
        self.reply(status, {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})

    def authenticate(self):
        if self.path != "/mcp":
            self.reply(404)
            return None
        self.server.purge()
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.server.origins | set(self.server.settings.allowed_origins):
            self.reply(403)
            return None
        try:
            identity, self.cookie = self.server.caller(self.headers, origin, self.command)
        except Refused as refused:  # a listed agent's Session JWT failed a check (Poppy 3.4, 5.3)
            return self.reply(400, {"error": refused.error})
        if identity is None:
            self.reply(401, **{"WWW-Authenticate": "Bearer"})
        return identity

    def do_DELETE(self):
        if self.authenticate():
            self.reply(405, Allow="POST")

    def do_GET(self):
        if self.path == "/.well-known/poppy.json":
            document = self.server.poppy()
            return self.reply(200, document) if document else self.reply(404)
        if self.path.partition("?")[0] != "/webmcp.js":
            return self.do_DELETE()
        if not self.server.settings.allowed_origins:
            return self.reply(404)
        body = page_script(spec for spec, _ in self.server.tools().values()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        if self.path != "/mcp":
            return self.reply(404)
        if self.headers.get("Origin") not in self.server.settings.allowed_origins:
            return self.reply(403)
        self.reply(204, **{"Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": _CORS_HEADERS,
                           "Access-Control-Max-Age": "600"})

    def do_POST(self):
        identity = self.authenticate()
        if identity is None:
            return
        accept = self.headers.get("Accept")
        media_types = {value.split(";")[0].strip() for value in accept.split(",")} if accept else set()
        if accept and not {"application/json", "text/event-stream"} <= media_types:
            return self.error(None, -32600, "Accept application/json and text/event-stream", 406)
        if self.headers.get_content_type() != "application/json":
            return self.error(None, -32600, "Expected application/json", 415)
        if self.headers.get("MCP-Protocol-Version", _VERSIONS[-1]) not in _VERSIONS:
            return self.error(None, -32600, "Unsupported MCP protocol version", 400)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.error(None, -32600, "Invalid content length", 400)
        if not 0 < length <= 65536:
            return self.error(None, -32600, "Expected a JSON body up to 64 KiB", 400 if length <= 0 else 413)
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            return self.error(None, -32700, "Parse error", 400)
        if (not isinstance(data, dict) or data.get("jsonrpc") != "2.0"
                or not isinstance(data.get("method"), str)
                or ("id" in data and type(data["id"]) not in (str, int))):
            return self.error(None, -32600, "Invalid request", 400)
        request_id, method, params = data.get("id"), data["method"], data.get("params", {})
        if not isinstance(params, dict):
            return self.error(request_id, -32602, "Expected object params", 400)
        if request_id is None:
            if method.startswith("notifications/"):
                return self.reply(202)
            return self.error(None, -32600, "Expected request ID", 400)
        if method == "tools/call":
            meta = params.get("_meta")
            if isinstance(meta, dict) and type(meta.get("progressToken")) in (str, int):
                return self.stream_tool(request_id, identity, params)
            return self.reply(200, self.tool_response(request_id, identity, params))
        try:
            if method == "initialize":
                version = params.get("protocolVersion")
                result = {"protocolVersion": version if version in _VERSIONS else _VERSIONS[0],
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": "actdesk", "version": "0.5.0"},
                          "instructions": "Show the customer the exact terms and the ask before relaying their answer."}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [spec for spec, _ in self.server.tools().values()]}
            else:
                return self.error(request_id, -32601, "Method not found")
        except _BadToolCall:
            return self.error(request_id, -32602, "Invalid tool name or arguments")
        except Exception:
            logger.error("Could not handle the desk's MCP request.")
            return self.error(request_id, -32603, "Internal error")
        return self.reply(200, {"jsonrpc": "2.0", "id": request_id, "result": result})

    def tool_response(self, request_id, identity, params):
        response = {"jsonrpc": "2.0", "id": request_id}
        try:
            response["result"] = self.call_tool(identity, params)
        except _BadToolCall:
            response["error"] = {"code": -32602, "message": "Invalid tool name or arguments"}
        except Exception:
            logger.error("Could not handle the desk's MCP request.")
            response["error"] = {"code": -32603, "message": "Internal error"}
        return response

    def stream_tool(self, request_id, identity, params):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(self.tool_response, request_id, identity, params)
            try:
                while True:
                    try:
                        response = pending.result(timeout=_TOOL_HEARTBEAT_SECONDS)
                        break
                    except TimeoutError:
                        self.wfile.write(b": waiting\n\n")
                payload = json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8")
                self.wfile.write(b"event: message\ndata: " + payload + b"\n\n")
            except (BrokenPipeError, ConnectionResetError):
                pass

    def call_tool(self, identity, params):
        name, args, meta = params.get("name"), params.get("arguments", {}), params.get("_meta", {})
        if not isinstance(name, str) or not isinstance(args, dict) or not isinstance(meta, dict):
            raise _BadToolCall
        notices = []
        tools = self.server.tools(on_write=notices.append, caller=caller_kind(self.headers))
        if name not in tools:
            raise _BadToolCall
        spec, handler = tools[name]
        if not _valid_arguments(spec.get("inputSchema", {}), args):
            raise _BadToolCall
        if name in _TOOLS:
            _validate_dates(name, args)
        key = self.server.settings.request_id_meta_key
        if name == "confirm" and key is not None and key in meta:
            if not isinstance(meta[key], str) or not meta[key]:
                raise _BadToolCall
            args = {**args, "request_key": meta[key]}
        contact = {key: args.pop(key) for key in _CONTACT if key in args} if name == "quote" else {}
        try:
            signature(handler).bind(identity, **args)
        except TypeError:
            raise _BadToolCall from None
        scope = getattr(self.server.adapter, "read_scope", nullcontext) if name != "confirm" else nullcontext
        try:
            if identity["id"] is not None and "ref" in identity:
                self.server.step_up(identity, caller_kind(self.headers), name, args)
            with scope():
                if identity["id"] is None and name in _NEEDS_REFERENCE:
                    raise _Refused("customer_ref_required", "This needs the customer's reference from their assistant.")
                customer = identity if name in ("offerings", "availability", "confirm", *_GUEST_TOOLS) else (
                    self.server.customer(identity, create=name == "quote" and (
                        self.server.settings.customers == "create"
                        or "ref" in identity and args.get("kind", "book") == "book"), contact=contact))
                payload = handler(customer, **args)
        except _Refused as refusal:
            payload = refusal.payload
        except AdapterError as error:
            if error.code not in ("not_found", "busy", "email_required", "ambiguous_customer") and not (
                    name in _GUEST_TOOLS and error.code == "unavailable"):
                raise
            payload = adapter_refusal(error, default_retry_after=None)
            if name in ("confirm", "status"):
                payload = with_reference(payload)
        if payload.get("reason") == "email_required":
            payload["message"] = "The booking system requires an email address."
        elif payload.get("reason") == "busy" and "retry_after" in payload:
            payload["message"] = f'The booking system is busy. Try again in {payload["retry_after"]} s.'
        for notice in notices:
            self.server.notifier.send(customer, notice["summary"], f'{notice["summary"]}\nReference {notice["reference"]}.')
        content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, allow_nan=False)}]
        return {"structuredContent": payload, "content": content}


class _BadToolCall(Exception):
    pass


def serve(settings, adapter, *, ready=None, clock=time):
    """Serve using a supplied adapter or construct one from a zero-argument factory at startup."""
    extension = load_module(settings.extensions, settings.config_dir) if settings.extensions else None
    with _DeskHTTP(settings, adapter() if callable(adapter) else adapter, clock, extension) as server:
        if ready is not None:
            ready(server)
        server.serve_forever(poll_interval=0.05)
