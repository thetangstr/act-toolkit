"""Verify Poppy 1.0 Session JWTs (personalagentprotocol.org/docs/1.0/spec, 4.1 and 5.2-5.3). Standard library only."""

import json
import logging
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from hashlib import sha256, sha384
from threading import Lock, Thread
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

WINDOW, SKEW, DAY = 60, 10, 86400  # a Session JWT's iat may be up to WINDOW s old, or SKEW s ahead
TIMEOUT, MAX_BYTES, DEFAULT_AGE, MAX_AGE, REFETCH = 3, 65536, 300, 3600, 60
_B64 = re.compile(r"[A-Za-z0-9_-]+")
_SID = re.compile(r"[A-Za-z0-9_-]{1,256}")  # Conversation ID characters (8.2)
_VERSION = re.compile(r"1\.(0|[1-9][0-9]*)")  # compatible with 1.0 (3.4)
_log = logging.getLogger(__name__)

# P-256 public parameters (SEC 2): field prime, curve coefficient b, group order, base point. a is -3.
P = 2**256 - 2**224 + 2**192 + 2**96 - 1
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _add(p, q):
    """Add two affine points; None is the point at infinity."""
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


def es256_verify(x, y, message, signature) -> bool:
    """ECDSA P-256 with SHA-256 (FIPS 186-4 6.4.2). The signature is r and s, 32 bytes each (RFC 7518 3.4)."""
    if len(signature) != 64 or not (0 <= x < P and 0 <= y < P) or (y * y - x * x * x + 3 * x - B) % P:
        return False
    r, s = int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
    if not (0 < r < N and 0 < s < N):
        return False
    w = pow(s, -1, N)
    point = _add(_times(int.from_bytes(sha256(message).digest(), "big") * w % N, G), _times(r * w % N, (x, y)))
    return point is not None and point[0] % N == r


def _mgf1(seed, size):
    return b"".join(sha384(seed + counter.to_bytes(4, "big")).digest() for counter in range(-(-size // 48)))[:size]


def ps384_verify(n, e, message, signature) -> bool:
    """RSASSA-PSS with SHA-384, MGF1-SHA-384 and a 48-byte salt (RFC 8017 8.1.2 and 9.1.2; RFC 7518 3.5)."""
    bits = n.bit_length() - 1
    size = (bits + 7) // 8
    if (len(signature) != (n.bit_length() + 7) // 8 or (s := int.from_bytes(signature, "big")) >= n or size < 98
            or e < 65537 or not e % 2):
        return False
    encoded = pow(s, e, n)
    if encoded.bit_length() > bits:  # the leftmost 8 * size - bits bits must be zero
        return False
    encoded = encoded.to_bytes(size, "big")
    masked, digest = encoded[:size - 49], encoded[size - 49:-1]
    block = bytearray(a ^ b for a, b in zip(masked, _mgf1(digest, size - 49)))
    block[0] &= 0xFF >> (8 * size - bits)
    return (encoded[-1] == 0xBC and not any(block[:-49]) and block[-49] == 1
            and sha384(bytes(8) + sha384(message).digest() + bytes(block[-48:])).digest() == digest)


class Refused(ValueError):
    """A Session JWT naming a listed agent failed a check. The message is safe to log; `error` is the reply (3.4)."""

    def __init__(self, reason, error="invalid_session"):
        super().__init__(reason)
        self.error = error


def _check(passed, reason):
    if not passed:
        raise Refused(reason)


def _b64(text) -> bytes:
    """Strict unpadded base64url: no other characters and no unused bits, so each value has one encoding."""
    _check(isinstance(text, str) and _B64.fullmatch(text), "not base64url")
    data = urlsafe_b64decode(text + "=" * (-len(text) % 4))
    _check(urlsafe_b64encode(data).rstrip(b"=").decode() == text, "not canonical base64url")
    return data


def _jws(token, typ, algs):
    """Split a compact JWS whose typ is exactly `typ` and whose alg is one of `algs`."""
    parts = token.split(".") if isinstance(token, str) else ()
    _check(len(parts) == 3, f"{typ} is not a compact JWS")
    header, claims = json.loads(_b64(parts[0])), json.loads(_b64(parts[1]))
    _check(isinstance(header, dict) and isinstance(claims, dict) and "crit" not in header, f"bad {typ}")
    _check(header.get("typ") == typ and header.get("alg") in algs, f"wrong typ or alg for {typ}")
    return header, claims, f"{parts[0]}.{parts[1]}".encode(), _b64(parts[2])


def _verify(jwk, alg, message, signature) -> bool:
    if not isinstance(jwk, dict) or jwk.get("alg", alg) != alg or jwk.get("use", "sig") != "sig":
        return False
    if alg == "ES256" and jwk.get("kty") == "EC" and jwk.get("crv") == "P-256":
        x, y = _b64(jwk.get("x")), _b64(jwk.get("y"))
        return len(x) == len(y) == 32 and es256_verify(int.from_bytes(x, "big"), int.from_bytes(y, "big"),
                                                       message, signature)
    if alg == "PS384" and jwk.get("kty") == "RSA":
        n, e = int.from_bytes(_b64(jwk.get("n")), "big"), int.from_bytes(_b64(jwk.get("e")), "big")
        return 2048 <= n.bit_length() <= 4096 and ps384_verify(n, e, message, signature)
    return False


def thumbprint(jwk) -> str:
    """RFC 7638 thumbprint of a P-256 public key."""
    members = {name: jwk[name] for name in ("crv", "kty", "x", "y")}
    canonical = json.dumps(members, sort_keys=True, separators=(",", ":")).encode()
    return urlsafe_b64encode(sha256(canonical).digest()).rstrip(b"=").decode()


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # urllib then raises HTTPError for the 3xx


_OPENER = build_opener(_NoRedirects, ProxyHandler({}))


def _fetch(url):
    """GET a JSON object without redirects, proxies or credentials; return it and its cache lifetime."""
    try:
        response = _OPENER.open(Request(url, headers={"Accept": "application/json"}), timeout=TIMEOUT)
    except HTTPError as error:  # any status but 2xx, including redirects
        error.close()
        raise
    with response:
        body = response.read(MAX_BYTES + 1)
        control = response.headers.get("Cache-Control", "")
    document = json.loads(body) if len(body) <= MAX_BYTES else None
    _check(isinstance(document, dict), f"{url} is not a JSON object of at most 64 KiB")
    ages = [value for name, _, value in (part.strip().partition("=") for part in control.lower().split(","))
            if name == "max-age" and value.isascii() and value.isdigit()]
    return document, min(max(int(ages[0]) if ages else DEFAULT_AGE, REFETCH), MAX_AGE)


def _origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


class PoppySessions:
    """Session JWTs from the listed Personal Agents, for one desk: its identifier and its /mcp URL.

    Fetches only the listed client_id URLs and the jwks_uri each names on its own origin."""

    def __init__(self, agents, audience, clock):
        self.agents, self.audience, self.htu, self.clock = frozenset(agents), audience, f"{audience}/mcp", clock
        self.keys, self.workers, self.users, self.logged = {}, {}, {}, {}
        self.locks, self.lock = {agent: Lock() for agent in self.agents}, Lock()

    def user(self, token, method, versions):
        """The verified (client_id, User ID), or None when the token names no listed agent: the caller is then
        signed out. When it names one and fails a check, logs why, never the token, and raises Refused (3.4, 5.3)."""
        try:
            agent = json.loads(_b64(token.split(".")[1])).get("iss")
            if agent not in self.agents:
                return None
        except Exception:
            return None
        try:
            if len(versions) != 1 or not _VERSION.fullmatch(versions[0]):
                raise Refused("Poppy-Version is missing or not 1.x", "version_unsupported")
            return self._verify(token, agent, method)
        except Exception as error:
            refused = error if isinstance(error, Refused) else Refused(type(error).__name__)
            # Reasons are fixed strings or class names, so this stays small; once a minute each, as outsiders choose.
            if (now := self.clock()) - self.logged.get((agent, str(refused)), -REFETCH) >= REFETCH:
                self.logged[agent, str(refused)] = now
                _log.warning("Refused a Poppy session from %s: %s", agent, refused)
            raise refused from None

    def _verify(self, token, agent, method):
        now = self.clock()
        header, claims, signed, signature = _jws(token, "poppy-session+jwt", ("ES256",))
        sub, sid, iat = claims.get("sub"), claims.get("sid"), claims.get("iat")
        # The claims first, as they cost no fetch or signature check; then the delegation and the signature.
        _check(claims.get("aud") == self.audience and claims.get("htm") == method and claims.get("htu") == self.htu,
               "aud, htm or htu doesn't name this request")
        _check(_number(iat) and now - WINDOW <= iat <= now + SKEW, "iat is outside the acceptance window")
        _check("ath" not in claims and _text(sub) and len(sub) <= 256 and isinstance(sid, str)
               and _SID.fullmatch(sid) and _text(claims.get("jti")), "a claim is missing or malformed")
        delegation_header, delegation, delegation_signed, delegation_signature = _jws(
            header.get("poppy_dlg"), "poppy-delegation+jwt", ("ES256", "PS384"))
        _check(_verify(self._key(agent, delegation_header.get("kid"), now), delegation_header["alg"],
                       delegation_signed, delegation_signature), "the delegation's signature or kid doesn't verify")
        iat, exp, key = delegation.get("iat"), delegation.get("exp"), delegation.get("cnf", {}).get("jwk")
        _check(delegation.get("iss") == agent and _number(iat) and _number(exp) and iat - SKEW <= now < exp
               and exp - iat <= DAY and _text(delegation.get("jti")), "the delegation is expired or malformed")
        _check(isinstance(key, dict) and "d" not in key and header.get("kid") == thumbprint(key),
               "kid isn't the delegated key's thumbprint")
        _check(_verify(key, "ES256", signed, signature), "the signature doesn't verify")
        # 5.2: "A Company MAY reject, with invalid_session, a Session JWT whose delegated key has already signed for a
        # different User ID while a delegation for the key lasts." Only verified keys get here, so this stays small.
        with self.lock:
            bound, until = self.users.get((agent, header["kid"]), (sub, 0))
            _check(bound == sub or now >= until, "the delegated key already signed for another User ID")
            if (agent, header["kid"]) not in self.users:
                self.users = {name: user for name, user in self.users.items() if user[1] > now}
            self.users[agent, header["kid"]] = sub, max(until, exp)
        return agent, sub

    def _key(self, agent, kid, now):
        """The agent's jwks_uri key named `kid`. Cached by max-age; an unknown kid refetches at most once a minute.

        Each agent has its own lock, so a slow agent never delays another. A failed fetch keeps unexpired keys."""
        with self.locks[agent]:
            expires, fetched, keys = self.keys.get(agent, (0, None, {}))
            if now >= expires or kid not in keys and now - fetched >= REFETCH:
                try:
                    fresh, age = self._fetch_in_time(agent)
                    expires, keys = now + age, fresh
                except Exception as error:  # failures count too, so a bad agent is fetched once a minute
                    # The class name only: the error's text can come from the agent's server.
                    _log.warning("Could not fetch the keys of Poppy agent %s: %s", agent, type(error).__name__)
                    expires, keys = (expires, keys) if now < expires else (now + REFETCH, {})
                self.keys[agent] = expires, now, keys
            return keys.get(kid)

    def _fetch_in_time(self, agent):
        """_fetch_keys in a thread, given up after TIMEOUT in all, DNS and headers included. While a fetch that was
        given up runs on, the agent's next fetch fails at once, so stuck fetches can't pile up."""
        if (worker := self.workers.get(agent)) and worker.is_alive():
            raise TimeoutError("the last fetch is still running")
        outcome = []
        self.workers[agent] = worker = Thread(target=_into, args=(outcome, self._fetch_keys, agent), daemon=True)
        worker.start()
        worker.join(TIMEOUT)
        if not outcome or isinstance(outcome[0], Exception):
            raise outcome[0] if outcome else TimeoutError(f"no reply in {TIMEOUT} s")
        return outcome[0]

    def _fetch_keys(self, agent):
        metadata, age = _fetch(agent)
        jwks_uri = metadata.get("jwks_uri")
        _check(metadata.get("client_id") == agent and isinstance(jwks_uri, str) and _origin(jwks_uri) == _origin(agent),
               "client metadata must name its own URL and a jwks_uri on its origin")
        jwks, jwks_age = _fetch(jwks_uri)
        keys = {key["kid"]: key for key in jwks.get("keys", ()) if isinstance(key, dict) and _text(key.get("kid"))}
        return keys, min(age, jwks_age)


def _into(outcome, function, *args):
    try:
        outcome.append(function(*args))
    except Exception as error:
        outcome.append(error)


def _number(value):
    return type(value) in (int, float) and value == value


def _text(value):
    return isinstance(value, str) and value != ""
