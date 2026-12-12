"""Shared canonical HTTPS URL, host, and privacy/secret validation (stdlib only).

Used across merchant serving origins, interface URLs, embedded prose URLs,
evidence references, ACT desk snapshots, and export traces so every boundary
enforces identical fail-closed rules.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import unquote, urlsplit

PRIVATE_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".invalid",
)

PRIVATE_PATH_SEGMENTS = frozenset({
    "admin",
    "administrator",
    "wp-admin",
    "internal",
    "private",
    "staff",
    "backoffice",
    "debug",
    "agent-bridge",
    "console",
    "phpmyadmin",
    "actuator",
    "intranet",
})

# Query keys containing any of these fragments are treated as credentials.
CREDENTIAL_QUERY_KEY_FRAGMENTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "apikey",
    "api_key",
    "api-key",
    "signature",
    "credential",
    "jwt",
)

CREDENTIAL_QUERY_KEYS = frozenset({
    "token",
    "api_key",
    "apikey",
    "secret",
    "key",
    "signature",
    "password",
    "auth",
    "access_token",
    "client_secret",
    "bearer",
    "sig",
    "sid",
    "session",
    "sessionid",
    "session_id",
    "authorization",
})

TEL_RE = re.compile(r"^tel:\+?[0-9][0-9\-() ]{5,24}$")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
SAFE_EMAIL_DOMAINS = frozenset({"example.com", "example.test"})
DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
TLD_LABEL_RE = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})$")
EMBEDDED_URL_RE = re.compile(r"https?://(?:\[[0-9A-Fa-f:.]+\])?[^\s<>'\"`)\]}\[]*", re.IGNORECASE)
ASCII_DIGITS_RE = re.compile(r"^[0-9]{1,5}$")
CONTROL_OR_SPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]")

_IPV4_NON_PUBLIC_NETS = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

_IPV6_NON_PUBLIC_NETS = (
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
)

# Patterns constructed without literal provider secrets or PEM headers so static
# repository hygiene checks never false-positive on this source file.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pem_block", re.compile(r"-{5}BEGIN [A-Z0-9][A-Z0-9 -]*-{5}[\s\S]*?-{5}END [A-Z0-9][A-Z0-9 -]*-{5}")),
    ("pem_header", re.compile(r"-{5}BEGIN [A-Z0-9][A-Z0-9 -]*-{5}")),
    ("jwt_token", re.compile(r"\b" + "ey" + r"J[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*")),
    (
        "provider_secret",
        re.compile(
            r"\b(?:(?:[srp]k_(?:live|test)_|sk-(?:proj-|ant-|svcacct-)?|gh[pousr]_|"
            r"github_pat_|glpat-|xox[baprs]-|xapp-|npm_|hf_|AIza)[A-Za-z0-9_-]{8,}|"
            r"(?:AKIA|ASIA)[A-Z0-9]{16})\b"
        ),
    ),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}\b", re.IGNORECASE)),
    ("basic_auth", re.compile(r"\bBasic\s+[A-Za-z0-9+/]{8,}={0,2}", re.IGNORECASE)),
    ("authorization_header", re.compile(r"\bAuthorization\s*:\s*\S+(?:\s+[A-Za-z0-9._~+/=-]{6,})?", re.IGNORECASE)),
    (
        "credential_assignment",
        re.compile(
            r"\b[A-Za-z0-9_-]*(?:api_key|apikey|api-key|token|secret|password|passwd)"
            r"\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{6,}['\"]?",
            re.IGNORECASE,
        ),
    ),
)


def find_text_secrets(text: Any) -> list[str]:
    """Return secret rule names matched inside text."""
    if not isinstance(text, str):
        return []
    return [name for name, pattern in SECRET_PATTERNS if pattern.search(text)]


def find_disallowed_emails(text: Any) -> list[str]:
    if not isinstance(text, str):
        return []
    found: list[str] = []
    for match in EMAIL_RE.finditer(text):
        domain = match.group(1).lower()
        if domain not in SAFE_EMAIL_DOMAINS:
            found.append(match.group(0))
    return found


def _is_non_public_ipv4(addr: ipaddress.IPv4Address) -> bool:
    return (
        not addr.is_global
        or addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or any(addr in net for net in _IPV4_NON_PUBLIC_NETS)
    )


def _is_non_public_ipv6(addr: ipaddress.IPv6Address) -> bool:
    if addr.ipv4_mapped is not None and _is_non_public_ipv4(addr.ipv4_mapped):
        return True
    if addr.sixtofour is not None and _is_non_public_ipv4(addr.sixtofour):
        return True
    if addr.teredo is not None:
        server, client = addr.teredo
        if _is_non_public_ipv4(server) or _is_non_public_ipv4(client):
            return True
    return (
        not addr.is_global
        or addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or any(addr in net for net in _IPV6_NON_PUBLIC_NETS)
    )


def _parse_whatwg_ipv4_number(part: str) -> tuple[bool, int | None]:
    """Parse one WHATWG IPv4 numeric component (decimal, octal, or 0x hex)."""
    if not part:
        return False, None
    lower = part.lower()
    if lower.startswith("0x"):
        digits = lower[2:]
        if not digits or not all(ch in "0123456789abcdef" for ch in digits):
            return True, None
        return True, int(digits, 16)
    if not (part.isascii() and part.isdigit()):
        return False, None
    if len(part) > 1 and part.startswith("0"):
        if not all(ch in "01234567" for ch in part):
            return True, None
        return True, int(part, 8)
    return True, int(part, 10)


def _classify_ipv4_host(host: str) -> tuple[bool, ipaddress.IPv4Address | None, bool]:
    """Classify browser-equivalent numeric IPv4 hosts (WHATWG URL standard).

    Returns (is_ipv4_attempt, parsed_ipv4_or_None, is_canonical_dotted_quad).
    """
    parts = host.split(".")
    if not parts or any(p == "" for p in parts):
        return False, None, False
    last_is_num, _ = _parse_whatwg_ipv4_number(parts[-1])
    if not last_is_num:
        return False, None, False
    if len(parts) > 4:
        return True, None, False

    values: list[int] = []
    for part in parts:
        is_num, val = _parse_whatwg_ipv4_number(part)
        if not is_num or val is None:
            return True, None, False
        values.append(val)

    for earlier in values[:-1]:
        if earlier > 255:
            return True, None, False
    last_limit = 256 ** (5 - len(values))
    if values[-1] >= last_limit:
        return True, None, False

    ipv4_int = values[-1]
    for idx, val in enumerate(values[:-1]):
        ipv4_int += val * (256 ** (3 - idx))

    canonical = (
        len(parts) == 4
        and all(part.isdigit() and (part == "0" or not part.startswith("0")) for part in parts)
    )
    return True, ipaddress.IPv4Address(ipv4_int), canonical


def _is_valid_punycode_label(label: str) -> bool:
    """A-labels must decode to a non-empty Unicode label that round-trips to the same A-label."""
    try:
        decoded = label.encode("ascii").decode("idna")
        return bool(decoded) and decoded.encode("idna").decode("ascii") == label
    except (UnicodeError, ValueError):
        return False


def validate_public_host(raw_host: str) -> tuple[str | None, str | None]:
    """Validate a public hostname or IP literal -> (canonical_host, error_code)."""
    if not isinstance(raw_host, str) or not raw_host:
        return None, "invalid_host"
    if CONTROL_OR_SPACE_RE.search(raw_host) or any(ch in raw_host for ch in ("\\", "%", "@", "/", "?", "#")):
        return None, "invalid_host"

    host = raw_host.strip()
    if not host.isascii():
        return None, "non_ascii_host"
    is_bracketed = host.startswith("[") or host.endswith("]")
    if is_bracketed or ":" in host:
        inner = host[1:-1] if (host.startswith("[") and host.endswith("]")) else host
        try:
            addr6 = ipaddress.IPv6Address(inner)
        except ValueError:
            return None, "invalid_ipv6_host"
        if _is_non_public_ipv6(addr6):
            return None, "private_or_local_host"
        return f"[{addr6.compressed}]", None

    lowered = host.lower()
    if lowered.startswith(".") or lowered.endswith(".") or ".." in lowered:
        return None, "invalid_host_labels"
    if lowered == "localhost" or any(lowered.endswith(suffix) for suffix in PRIVATE_HOST_SUFFIXES):
        return None, "private_or_local_host"

    is_ipv4_attempt, ipv4_addr, is_canonical_v4 = _classify_ipv4_host(lowered)
    if is_ipv4_attempt:
        if ipv4_addr is None or not is_canonical_v4:
            return None, "private_or_shorthand_ip_host"
        if _is_non_public_ipv4(ipv4_addr):
            return None, "private_or_local_host"
        return str(ipv4_addr), None

    if len(lowered) > 253:
        return None, "invalid_host_labels"
    labels = lowered.split(".")
    if len(labels) < 2:
        return None, "single_label_host_rejected"
    for label in labels:
        if not DNS_LABEL_RE.fullmatch(label):
            return None, "invalid_host_labels"
        if label.startswith("xn--") and not _is_valid_punycode_label(label):
            return None, "invalid_punycode_label"
    if not TLD_LABEL_RE.fullmatch(labels[-1]):
        return None, "invalid_host_labels"
    return lowered, None


def _split_netloc_host_port(netloc: str) -> tuple[str | None, int | None, str | None]:
    """Parse raw host and optional port from netloc without accepting userinfo or blank ports."""
    if not netloc or "@" in netloc:
        return None, None, "url_userinfo"
    if netloc.startswith("["):
        end = netloc.find("]")
        if end == -1:
            return None, None, "invalid_ipv6_host"
        raw_host = netloc[: end + 1]
        rest = netloc[end + 1 :]
        if not rest:
            return raw_host, None, None
        if not rest.startswith(":") or not ASCII_DIGITS_RE.fullmatch(rest[1:]):
            return None, None, "invalid_port"
        port = int(rest[1:])
        if not 1 <= port <= 65535:
            return None, None, "invalid_port"
        return raw_host, port, None

    if netloc.count(":") > 1:
        return None, None, "invalid_host"
    if ":" in netloc:
        raw_host, port_str = netloc.rsplit(":", 1)
        if not ASCII_DIGITS_RE.fullmatch(port_str):
            return None, None, "invalid_port"
        port = int(port_str)
        if not 1 <= port <= 65535:
            return None, None, "invalid_port"
        return raw_host, port, None
    return netloc, None, None


def normalize_public_origin(origin: Any) -> tuple[str | None, str | None, str | None]:
    """Validate and normalize an https:// origin -> (normalized_origin, domain, error)."""
    if not isinstance(origin, str) or not origin.strip() or CONTROL_OR_SPACE_RE.search(origin) or "\\" in origin:
        return None, None, "origin must be a non-empty https:// URL without whitespace"
    if not origin.isascii():
        return None, None, "origin must be ASCII (use punycode for internationalized hosts)"
    parts = urlsplit(origin)
    if parts.scheme.lower() != "https":
        return None, None, "public origin must use https://"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return None, None, "origin must not contain userinfo"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None, None, "origin must not include a path, query, or fragment"
    raw_host, port, netloc_err = _split_netloc_host_port(parts.netloc)
    if netloc_err or not raw_host:
        return None, None, f"origin authority is invalid ({netloc_err or 'missing_host'})"
    canon_host, host_err = validate_public_host(raw_host)
    if host_err or not canon_host:
        return None, None, f"origin host rejected ({host_err})"
    domain = canon_host if port in (None, 443) else f"{canon_host}:{port}"
    return f"https://{domain}", domain, None


def _has_private_or_traversal_path(path: str) -> bool:
    """Inspect both raw and percent-decoded path segments for private/admin routes or traversal."""
    variants = [path]
    decoded_once = unquote(path)
    if decoded_once not in variants:
        variants.append(decoded_once)
    decoded_twice = unquote(decoded_once)
    if decoded_twice not in variants:
        variants.append(decoded_twice)

    for candidate in variants:
        if "\\" in candidate:
            return True
        for segment in candidate.split("/"):
            if not segment:
                continue
            seg_lower = segment.lower()
            if seg_lower in ("..", "."):
                return True
            if seg_lower in PRIVATE_PATH_SEGMENTS or seg_lower.startswith("wp-admin"):
                return True
    return False


def _has_nested_url(component: str) -> bool:
    """Detect URLs (absolute or scheme-relative) nested in a query or fragment, raw or percent-decoded."""
    if not component:
        return False
    variants = {component, unquote(component), unquote(unquote(component))}
    for candidate in variants:
        if "://" in candidate:
            return True
        for pair in re.split(r"[&;]", candidate):
            value = pair.split("=", 1)[1] if "=" in pair else pair
            if value.strip().startswith("//"):
                return True
    return False


def normalize_public_url(
    url: Any,
    *,
    allow_tel: bool = False,
    allow_fragment: bool = False,
) -> tuple[str | None, str]:
    """Validate and canonicalize a public URL -> (canonical_url_or_None, reason_code)."""
    if not isinstance(url, str) or not url.strip() or CONTROL_OR_SPACE_RE.search(url) or "\\" in url:
        return None, "invalid_or_blank_url"
    if allow_tel and url.startswith("tel:"):
        return (url, "validated_tel_target") if TEL_RE.fullmatch(url) else (None, "invalid_tel_target")

    if not urlsplit(url).netloc.isascii():
        return None, "rejected_non_ascii_host"
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        return None, "rejected_non_https_url"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return None, "rejected_url_userinfo"
    if not allow_fragment and parts.fragment:
        return None, "rejected_url_fragment"

    raw_host, port, netloc_err = _split_netloc_host_port(parts.netloc)
    if netloc_err or not raw_host:
        return None, f"rejected_{netloc_err or 'invalid_host'}"
    canon_host, host_err = validate_public_host(raw_host)
    if host_err or not canon_host:
        return None, f"rejected_{host_err or 'invalid_host'}"

    if _has_private_or_traversal_path(parts.path):
        return None, "rejected_private_or_admin_path"

    if parts.query:
        for pair in parts.query.split("&"):
            key_raw = pair.split("=", 1)[0].strip()
            key = unquote(key_raw).strip().lower()
            if key in CREDENTIAL_QUERY_KEYS or any(frag in key for frag in CREDENTIAL_QUERY_KEY_FRAGMENTS):
                return None, "rejected_credential_query_param"

    if _has_nested_url(parts.query) or _has_nested_url(parts.fragment):
        return None, "rejected_nested_url"

    if find_text_secrets(url):
        return None, "rejected_secret_in_url"

    domain = canon_host if port in (None, 443) else f"{canon_host}:{port}"
    rebuilt = f"https://{domain}{parts.path}"
    if parts.query:
        rebuilt += f"?{parts.query}"
    if allow_fragment and parts.fragment:
        rebuilt += f"#{parts.fragment}"
    return rebuilt, "validated_public_https_url"


def validate_public_url(
    url: Any,
    *,
    allow_tel: bool = False,
    allow_fragment: bool = False,
) -> tuple[bool, str]:
    canon, reason = normalize_public_url(url, allow_tel=allow_tel, allow_fragment=allow_fragment)
    return canon is not None, reason


def canonical_host_and_path(url: str) -> tuple[str, str] | None:
    """Return canonical (domain, normalized_path) for grounding comparisons, ignoring fragment."""
    canon, _ = normalize_public_url(url, allow_tel=False, allow_fragment=True)
    if canon is None:
        return None
    parts = urlsplit(canon)
    domain = parts.netloc.lower()
    path = parts.path.rstrip("/") or "/"
    return domain, path


def _trim_embedded_url(candidate: str) -> str:
    trimmed = candidate
    while trimmed and trimmed[-1] in ".,;:!?)":
        trimmed = trimmed[:-1]
    return trimmed


def find_unsafe_embedded_urls(text: Any) -> list[tuple[str, str]]:
    """Return [(url, reason_code), ...] for every unsafe HTTP/HTTPS URL embedded in text."""
    if not isinstance(text, str) or "://" not in text:
        return []
    unsafe: list[tuple[str, str]] = []
    for match in EMBEDDED_URL_RE.finditer(text):
        url = _trim_embedded_url(match.group(0))
        ok, reason = validate_public_url(url, allow_tel=False, allow_fragment=True)
        if not ok:
            unsafe.append((url, reason))
    return unsafe


def redact_unsafe_embedded_urls(
    text: str,
    field_path: str,
    redactions: list[dict[str, str]],
) -> str:
    """Replace any embedded unsafe HTTP/HTTPS URL with [REDACTED_UNSAFE_URL] and record reason."""
    if not isinstance(text, str) or "://" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        url = _trim_embedded_url(raw)
        suffix = raw[len(url) :]
        ok, reason = validate_public_url(url, allow_tel=False, allow_fragment=True)
        if ok:
            return raw
        redactions.append({
            "source_field": field_path,
            "rule": reason,
            "action": "redacted_unsafe_url",
        })
        return "[REDACTED_UNSAFE_URL]" + suffix

    return EMBEDDED_URL_RE.sub(_replace, text)
