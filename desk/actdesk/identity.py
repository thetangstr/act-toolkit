"""Resolve customers from the bearer identity file or a guest reference (contract C1)."""

import base64
import hmac
import json
import logging
import os
import re
import secrets
from contextlib import nullcontext
from hashlib import sha256
from inspect import signature
from math import ceil
from pathlib import Path

from actdesk.adapter import AdapterError

logger = logging.getLogger(__name__)

class BearerFileIdentity:
    def __init__(self, path):
        self.path = Path(path)

    def resolve(self, headers) -> dict[str, str] | None:
        authorizations = [value for name, value in headers.items() if name.lower() == "authorization"]
        if len(authorizations) != 1:
            return None
        scheme, _, supplied = authorizations[0].partition(" ")
        if scheme.lower() != "bearer" or not supplied or any(char.isspace() for char in supplied):
            return None
        try:
            customers = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(customers, dict):
            return None
        supplied = supplied.encode("utf-8")
        customer = None
        for expected, details in customers.items():
            if hmac.compare_digest(supplied, expected.encode("utf-8")):
                customer = details
        if not isinstance(customer, dict):
            return None
        fields = ("alias", "name", "email", "phone")
        if not all(isinstance(customer.get(field), str) for field in fields):
            return None
        if not customer["alias"] or not (customer["email"] or customer["phone"]):
            return None
        return {"id": customer["alias"], **{field: customer[field] for field in fields}}


CLAIM_SECONDS, CLAIM_TRIES = 600, 5
HOUR, DAY = 3600, 86400
CODES_PER_DAY, MISSES_PER_DAY, NEW_PER_REF_PER_DAY = 5, 10, 3
COOKIE = "act_guest"
_VISITOR = re.compile(r"([A-Za-z0-9_-]{43})\.([0-9a-f]{64})")
_DOOR = re.compile(r"([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]{43})")  # ACT-Door-Assertion: payload.signature
_DOOR_KEYS, _JTI = ("v", "aud", "iat", "exp", "jti"), re.compile(r"[A-Za-z0-9_-]{22,}")
_REF = re.compile(r"[A-Za-z0-9_-]{1,256}")
_SENT = {"status": "code_sent", "message": "If that phone number belongs to a customer, we sent it a 6-digit code. "
                                           "Ask the customer for it. It expires in 10 minutes."}


def _refused(reason, message):
    return {"status": "refused", "reason": reason, "message": message}


def _held(wait):
    return {**_refused("claim_locked", f"Too many codes or wrong tries for that number. Try again in {wait} s."),
            "retry_after": wait}


def _single(headers, name, size=256):
    values = headers.get_all(name) or []
    value = values[0].strip() if len(values) == 1 else ""
    return value if value and len(value) <= size and not any(char.isspace() for char in value) else None


def _key(directory):
    """The desk's key for hashing references, created with mode 0600 on first run."""
    path = Path(directory) / "guest.key"
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if len(key := path.read_bytes()) != 32:
            raise ValueError(f"{path} is damaged; restore it from a backup") from None
        return key
    with os.fdopen(descriptor, "wb") as file:
        file.write(key := secrets.token_bytes(32))
    return key


def _times(db, kind, key, seconds, now):
    """When this kind of event happened within the window, newest first; key None counts the whole desk."""
    where, args = ("", ()) if key is None else (" AND key = ?", (key,))
    return [row[0] for row in db.execute(f"SELECT at FROM hits WHERE kind = ? AND at > ?{where} ORDER BY at DESC",
                                         (kind, now - seconds, *args))]


def _wait(times, limit, seconds, now):
    """Seconds until fewer than `limit` of these times remain in the window, or 0."""
    return ceil(times[limit - 1] + seconds - now) if len(times) >= limit else 0


def _hit(db, kind, key, now):
    db.execute("INSERT INTO hits VALUES (?, ?, ?)", (kind, key, now))


OF_CUSTOMER = "CAST(json_extract(customer_json, '$.id') AS TEXT) = ?"


def unlink(db, where, *args):
    """Delete the links matching `where`, the live codes their references started, and the live codes waiting
    for their customers; return how many links. `where` is a constant: pass every value in `args`."""
    db.execute(f"DELETE FROM claims WHERE NOT used AND (ref IN (SELECT ref FROM guests WHERE {where}) OR ({where}))",
               args * 2)
    return db.execute(f"DELETE FROM guests WHERE {where}", args).rowcount


class Guests:
    """Guest references (C1): which headers to trust, their customer bindings, and phone claims."""

    def __init__(self, journal, adapter, *, enabled, secret, send, clock, business_name, limits):
        self.journal, self.adapter, self.enabled, self.secret = journal, adapter, enabled, secret
        self.send, self.clock, self.business_name = send, clock, business_name
        self.audience = limits.get("front_door_business")
        self.texts_per_hour = limits.get("texts_per_hour", 30)
        self.new_per_hour = limits.get("new_customers_per_hour", 20)
        self.key = _key(journal.path.parent) if enabled else None
        self.sessions = None  # the server's PoppySessions, once it knows its public URL

    def screen(self, headers, method="POST"):
        """Keep only reference headers the desk trusts. ACT-Customer-Ref comes only from a valid front-door
        assertion; a call that sends any assertion never uses its Authorization.

        Poppy-Session needs a Session JWT that `sessions` verifies, on a call that is not front-door and has no
        Authorization: the desk issues Personal Agents no access tokens, so it can't check the binding 5.3 asks
        for. A verified header is replaced by its (client_id, User ID), which `reference` hashes; one from a
        listed agent that fails raises Refused. Returns whether the call came through the front door."""
        assertions, authorizations = headers.get_all("ACT-Door-Assertion") or [], headers.get_all("Authorization")
        door = self.door(assertions) if self.enabled and self.secret is not None else None
        token = _single(headers, "Poppy-Session", 8192)
        user = (self.sessions.user(token, method, headers.get_all("Poppy-Version") or [])
                if self.enabled and self.sessions and token and not door and not authorizations else None)
        kept = {"ACT-Customer-Ref": door and door["ref"], "Poppy-Session": json.dumps(user) if user else None}
        for name, value in kept.items():
            del headers[name]
            if value:
                headers[name] = value
        if self.enabled and assertions:
            del headers["Authorization"]
        del headers["ACT-Door-Assertion"], headers["ACT-Visitor"]
        return door is not None

    def door(self, assertions):
        """Check the one front-door assertion and record its jti until it expires, so it works once.

        Returns {"ref": the reference, or None when signed out or unusable}, or None when the call is not
        front-door. Duplicate keys and any encoding but UTF-8 make it not front-door."""
        match = _DOOR.fullmatch(assertions[0].strip()) if len(assertions) == 1 else None
        if match is None:
            return None
        signature = hmac.new(self.secret.encode(), b"act-door/v1\0" + match[1].encode(), sha256).digest()
        if not hmac.compare_digest(match[2], base64.urlsafe_b64encode(signature).rstrip(b"=").decode()):
            return None
        try:
            claims = json.loads(base64.urlsafe_b64decode(match[1] + "=" * (-len(match[1]) % 4)).decode(),
                                object_pairs_hook=lambda pairs: dict(pairs) if len(dict(pairs)) == len(pairs) else None)
        except (ValueError, RecursionError):
            return None
        now = self.clock()
        if (not isinstance(claims, dict) or claims.keys() - {"ref"} != set(_DOOR_KEYS)
                or [type(claims[key]) for key in _DOOR_KEYS] != [int, str, int, int, str]
                or claims["v"] != 1 or claims["aud"] != self.audience or not _JTI.fullmatch(claims["jti"])
                or not (claims["iat"] <= now + 30 and claims["exp"] > now and claims["exp"] - claims["iat"] <= 120)):
            return None
        ref = claims.get("ref") if isinstance(claims.get("ref"), str) and _REF.fullmatch(claims["ref"]) else None
        with self.journal.transaction() as db:
            seen = db.execute("INSERT OR IGNORE INTO door_jtis VALUES (?, ?)",
                              (self.reference("jti", claims["jti"]), claims["exp"])).rowcount == 0
        return None if seen else {"ref": ref}

    def visitor(self, headers, origin, *, secure):
        """The fourth source: a desk-issued cookie, valid only from the listed origin it was issued to.

        Call with a listed origin only. Keeps a valid cookie's visitor ID as ACT-Visitor. A call with no
        cookie gets a new visitor ID; returns its Set-Cookie value, or None. A cookie bound to another
        origin, or forged, is refused and not replaced."""
        presented = [value for header in headers.get_all("Cookie") or [] for name, _, value in
                     (part.strip().partition("=") for part in header.split(";")) if name == COOKIE]
        for value in presented:
            if (match := _VISITOR.fullmatch(value)) and hmac.compare_digest(match[2], self._seal(match[1], origin)):
                headers["ACT-Visitor"] = match[1]
                return None
        if presented:
            return None
        headers["ACT-Visitor"] = visitor = secrets.token_urlsafe(32)
        scope = "Secure; SameSite=None; Partitioned" if secure else "SameSite=Lax"  # Lax: loopback only
        return f"{COOKIE}={visitor}.{self._seal(visitor, origin)}; Path=/mcp; HttpOnly; {scope}"

    def _seal(self, visitor, origin):
        return hmac.new(self.key, f"{COOKIE}\0{origin}\0{visitor}".encode(), sha256).hexdigest()

    def reference(self, kind, value):
        """Name a reference by a keyed hash, so the journal never holds a session or subject."""
        return f"{kind}:{hmac.new(self.key, value.encode(), sha256).hexdigest()}"

    def enrol(self, ref):
        """Count a try to create a customer at quote, or return the seconds until this reference, and the desk,
        may try again. A try counts whether or not the booking system takes it, so a refused duplicate costs the same."""
        now = self.clock()
        with self.journal.transaction() as db:
            mine, desk = _times(db, "enrol", ref, DAY, now), _times(db, "enrol", None, HOUR, now)
            if not (wait := max(_wait(mine, NEW_PER_REF_PER_DAY, DAY, now), _wait(desk, self.new_per_hour, HOUR, now))):
                _hit(db, "enrol", ref, now)
        return wait

    def customer(self, ref, db=None):
        with self.journal.transaction() if db is None else nullcontext(db) as connection:
            row = connection.execute("SELECT customer_json FROM guests WHERE ref = ?", (ref,)).fetchone()
        return json.loads(row["customer_json"]) if row else None

    def bind(self, ref, customer, db=None, *, verified=False):
        """Bind a reference. A claim verifies its binding and drops unverified ones to the same customer.

        Keeps only the native ID, so the journal holds no name, email or phone. Remembers which customers quote
        made, until a claim proves one, so a phone lookup can set them aside (see find_by_phone)."""
        details = json.dumps({"id": customer["id"]})
        with self.journal.transaction() if db is None else nullcontext(db) as connection:
            connection.execute("""INSERT INTO guests VALUES (?, ?, ?) ON CONFLICT(ref) DO UPDATE
                               SET customer_json = excluded.customer_json, verified = excluded.verified
                               WHERE excluded.verified OR NOT guests.verified""", (ref, details, int(verified)))
            if verified:
                connection.execute("""DELETE FROM guests WHERE ref != ? AND NOT verified
                                   AND json_extract(customer_json, '$.id') = ?""", (ref, customer["id"]))
                connection.execute("DELETE FROM made WHERE customer = ?", (customer["id"],))
            else:  # only quote makes unverified bindings, each to a customer it just created
                digits = "".join(filter(str.isdigit, customer["phone"] or ""))
                connection.execute("INSERT OR IGNORE INTO made VALUES (?, ?)",
                                   (customer["id"], self.reference("phone", digits) if digits else None))

    def made(self):
        """The customers quote made that no claim has proved, oldest first, each with its number's keyed hash."""
        with self.journal.transaction() as db:
            return [tuple(row) for row in db.execute("SELECT customer, phone FROM made ORDER BY rowid")]

    def find(self, find, *args):
        """Call an adapter lookup, setting aside the customers quote made if it takes `ignoring`."""
        ignores = "ignoring" in signature(find).parameters
        return find(*args, ignoring={customer for customer, _ in self.made()}) if ignores else find(*args)

    def find_by_phone(self, phone):
        """The one customer with this number that the desk didn't make, else the only one, else the oldest that
        quote made with it.

        Quote makes customers from typed details without looking them up, so its records come last. Several
        customers the desk didn't make match none. Desks that create customers require `ignoring` (see server)."""
        find = getattr(self.adapter, "find_customer_by_phone", None)
        if find is None:
            return self.adapter.find_customer({"name": "", "email": "", "phone": phone})
        if not (made := self.made()):
            return find(phone)
        key, ids = self.reference("phone", "".join(filter(str.isdigit, phone))), {customer for customer, _ in made}
        try:
            if customer := find(phone, ignoring=ids):
                return customer
        except TypeError:  # a wrapper hid a lookup without `ignoring`; never look the number up without it
            logger.error("The adapter's find_customer_by_phone does not take ignoring; claims answer unavailable.")
            raise AdapterError("unavailable") from None
        try:  # the only customer with the number, whoever made it, even if staff changed its phone since
            return find(phone)
        except AdapterError as error:
            if error.code != "ambiguous_customer":
                raise
        for leave_in in [customer for customer, typed in made if typed == key]:
            if customer := find(phone, ignoring=ids - {leave_in}):
                return customer
        return None

    def holder(self, phone):
        """Key a claim by a keyed hash of the digits and, when one customer matches, by that customer too.

        Every limit applies to each key, so the answer is the same whether or not the number is a customer's,
        whatever quotes made in between. A number shared by several customers matches none."""
        digits = "".join(filter(str.isdigit, phone))
        try:
            customer = self.find_by_phone(phone.strip()) if digits else None
        except AdapterError as error:
            if error.code != "ambiguous_customer":
                raise
            customer = None
        return [self.reference("phone", digits)] + ([f'customer:{customer["id"]}'] if customer else []), customer

    def claim_start(self, identity, phone):
        if "ref" not in identity:
            return _refused("unsupported", "This customer is already linked.")
        (keys, customer), now = self.holder(phone), self.clock()
        code, salt = f"{secrets.randbelow(10 ** 6):06d}", secrets.token_hex(16)
        with self.journal.transaction() as db:
            # The same limits apply whether or not the number is a customer's, so refusals reveal nothing.
            held = pending = 0
            for key in keys:
                codes = _times(db, "code", key, DAY, now)
                held = max(held, _wait(_times(db, "lock", key, DAY, now), 1, DAY, now),
                           _wait(codes, CODES_PER_DAY, DAY, now))
                row = db.execute("SELECT used, expires_at FROM claims WHERE key = ?", (key,)).fetchone()
                live = ceil(row["expires_at"] - now) if row and not row["used"] and row["expires_at"] > now else 0
                backoff = ceil(codes[0] + min(60 * 2 ** (len(codes) - 1), HOUR) - now) if codes else 0
                pending = max(pending, live, backoff)
            if held:
                return _held(held)
            if pending > 0:
                return {**_refused("claim_pending", f"A code for that number was just sent. Try again in {pending} s."),
                        "retry_after": pending}
            # Every code counts against the desk's text cap, sent or not, so the cap can't tell numbers apart.
            # A text is counted once, under "text", since a matched number's code counts under both its keys.
            if wait := _wait(_times(db, "text", "desk", HOUR, now), self.texts_per_hour, HOUR, now):
                return {**_refused("rate_limited", f"Too many codes right now. Try again in {wait} s."),
                        "retry_after": wait}
            db.execute("INSERT OR REPLACE INTO claims VALUES (?, ?, ?, ?, ?, 0, ?, 0)",
                       (keys[-1], identity["ref"], json.dumps({"id": customer["id"]}) if customer else None, salt,
                        sha256((salt + code).encode()).hexdigest(), now + CLAIM_SECONDS))
            for key in keys:
                _hit(db, "code", key, now)
            _hit(db, "text", "desk", now)
            self.journal.append_event(identity["ref"], "claim_started", None, {}, db=db)
        if customer:
            self.send(customer["phone"] or phone.strip(), f"{self.business_name}: your code is {code}. "
                                                         "It expires in 10 minutes. Never share this code.")
        return dict(_SENT)

    def claim_finish(self, identity, phone, code, sign_out_others=False):
        if "ref" not in identity:
            return _refused("unsupported", "This customer is already linked.")
        invalid = _refused("claim_invalid", "That code is not valid. Check it, or start again with claim_start.")
        (keys, _), now = self.holder(phone), self.clock()
        with self.journal.transaction() as db:
            row = db.execute(f"SELECT * FROM claims WHERE key IN ({', '.join('?' * len(keys))}) "
                             "ORDER BY expires_at DESC", keys).fetchone()
            if row is None or row["used"] or row["ref"] != identity["ref"]:
                return invalid
            if wait := max(_wait(_times(db, "lock", key, DAY, now), 1, DAY, now) for key in keys):
                return _held(wait)
            if row["expires_at"] <= now:
                return _refused("claim_expired", "That code has expired. Start again with claim_start.")
            if row["attempts"] >= CLAIM_TRIES:
                return _refused("claim_locked", "Too many wrong codes. Wait for the code to expire, then start again.")
            supplied = sha256((row["salt"] + code.strip()).encode()).hexdigest()
            if not hmac.compare_digest(supplied, row["digest"]) or row["customer_json"] is None:
                db.execute("UPDATE claims SET attempts = attempts + 1 WHERE key = ?", (row["key"],))
                for key in keys:
                    _hit(db, "miss", key, now)
                misses = max(len(_times(db, "miss", key, DAY, now)) for key in keys)
                for key in keys if misses >= MISSES_PER_DAY else ():
                    _hit(db, "lock", key, now)
                self.journal.append_event(identity["ref"], "claim_refused", None, {}, db=db)
                return {**invalid, "attempts_left": max(0, min(CLAIM_TRIES - row["attempts"] - 1,
                                                               MISSES_PER_DAY - misses))}
            db.execute("UPDATE claims SET used = 1 WHERE key = ?", (row["key"],))
            customer = json.loads(row["customer_json"])
            if sign_out_others:
                others = unlink(db, f"{OF_CUSTOMER} AND ref != ?", str(customer["id"]), identity["ref"])
                self.journal.append_event(customer["id"], "links_revoked", None, {"count": others}, db=db)
            self.bind(identity["ref"], customer, db=db, verified=True)
            self.journal.append_event(identity["ref"], "claimed", None, {}, db=db)
        result = {"status": "claimed", "message": "Linked. This assistant can now see and manage that customer's bookings."}
        return {**result, "signed_out_others": others} if sign_out_others else result
