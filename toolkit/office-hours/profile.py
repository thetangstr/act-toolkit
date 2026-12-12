"""Verified merchant capability profile builder, validator, redactor, and exporter.

Pure Python standard library implementation extending Component 1 (Survey and
Office Hours) without inventing a second interview or rebuilding ACT's desk.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Any

from adapters import AdapterResult
from adapters.poppy import PoppyAdapter
from schema_check import load_schema, schema_errors
from adapters.url_safety import (
    CREDENTIAL_QUERY_KEYS,
    EMAIL_RE,
    PRIVATE_HOST_SUFFIXES,
    PRIVATE_PATH_SEGMENTS,
    SAFE_EMAIL_DOMAINS,
    SECRET_PATTERNS,
    TEL_RE,
    canonical_host_and_path,
    find_disallowed_emails,
    find_text_secrets,
    find_unsafe_embedded_urls,
    normalize_public_origin,
    normalize_public_url,
    redact_unsafe_embedded_urls,
    validate_public_url,
)

SCHEMA_VERSION = "1.0"
ARTIFACT_GUARANTEE = "spec_valid_declaration_only_not_runtime_proof"
ARTIFACT_KINDS = ("internal_capability_profile", "public_capability_profile")
INTERNAL_SENSITIVITY = "internal_restricted_do_not_publish"
PUBLIC_SENSITIVITY = "public_approved_projection"
ARTIFACT_SENSITIVITIES = (INTERNAL_SENSITIVITY, PUBLIC_SENSITIVITY)
JOURNEY_STATUSES = ("supported", "unsupported", "unknown", "intentional_human_handoff")
INTERFACE_KINDS = (
    "signed_out_web",
    "authenticated_web",
    "existing_api",
    "existing_mcp",
    "staff_handoff",
)
AUTH_MECHANISMS = (
    "none",
    "session_cookie",
    "api_key",
    "oauth2",
    "poppy_session",
    "staff_channel",
)
IDENTITY_KINDS = ("none", "guest_contact", "customer_account", "staff_verified")
CONSENT_MECHANISMS = (
    "none_read_only",
    "web_checkout_confirmation",
    "explicit_human_approval",
    "staff_confirmation",
    "unknown",
)
VERIFICATION_LEVELS = ("declared", "observed", "independently_completed")
EVIDENCE_SOURCES = (
    "inventory.json",
    "decisions.json",
    "map.json",
    "bridge.json",
    "survey/findings.jsonl",
    "inspected_url",
)
OBSERVATION_STATUSES = ("observed", "not_observed", "not_on_site")
AUTHORITATIVE_OUTCOMES = (
    "independently_completed",
    "reaches_final_confirmation_only",
    "blocked",
    "unknown",
    "wrong_terms",
    "unsupported",
)
EVALUATOR_MODES = ("offline_synthetic_fixture", "independent_runtime_eval")
CANONICAL_JOURNEY_ORDER = ("book", "change", "cancel")
MATERIAL_TERM_KEYS = (
    "price",
    "tax_and_fees",
    "deposit",
    "cancellation_change_policy",
    "waivers_and_eligibility",
)

JOURNEY_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_STATUS_LABELS = {
    "supported": "Available",
    "intentional_human_handoff": "Handled by staff",
    "unsupported": "Not available",
    "unknown": "Unconfirmed (unknown)",
}
_VERIFICATION_LABELS = {
    "declared": "merchant declaration",
    "observed": "observed in merchant documentation or site",
    "independently_completed": "independently verified",
}
_INTERFACE_KIND_LABELS = {
    "signed_out_web": "Public web page",
    "authenticated_web": "Signed-in web page",
    "existing_api": "REST API",
    "existing_mcp": "MCP server",
    "staff_handoff": "Staff contact",
}


def canonical_json(data: Any) -> str:
    """Serialize deterministically with sorted keys and stable formatting."""
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"


def sha256_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def sha256_json(data: Any) -> str:
    return sha256_bytes(canonical_json(data).encode("utf-8"))


def opaque_url_digest(url: Any) -> str:
    """Return a short opaque SHA-256 prefix without disclosing host, path, or query."""
    text = url if isinstance(url, str) else ""
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def read_json_strict(path: Path) -> Any:
    def invalid_constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant {value}")

    return json.loads(path.read_text(encoding="utf-8"), parse_constant=invalid_constant)


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _require_bool(value: Any, field: str, *, default: bool | None = None) -> bool:
    """Enforce strict Python boolean type (rejecting strings like 'false' or ints 0/1)."""
    if value is None and default is not None:
        return default
    if type(value) is not bool:
        raise ValueError(f"{field}: expected boolean (true or false), got {type(value).__name__}")
    return value


def _is_iso_datetime(value: Any) -> bool:
    if not _nonempty_str(value):
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.utcoffset() is not None


def scan_and_redact_text(
    text: str,
    field_path: str,
    redactions: list[dict[str, str]],
) -> str:
    """Strip secrets/tokens, unapproved emails, and embedded unsafe URLs."""
    result = text
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(result):
            result = pattern.sub("[REDACTED_SECRET]", result)
            redactions.append({
                "source_field": field_path,
                "rule": name,
                "action": "redacted_before_export",
            })

    def _replace_email(match: re.Match[str]) -> str:
        domain = match.group(1).lower()
        if domain in SAFE_EMAIL_DOMAINS:
            return match.group(0)
        redactions.append({
            "source_field": field_path,
            "rule": "unapproved_email",
            "action": "redacted_before_export",
        })
        return "[REDACTED_EMAIL]"

    result = EMAIL_RE.sub(_replace_email, result)
    result = redact_unsafe_embedded_urls(result, field_path, redactions)
    return result


def _validate_consumed_bridge(bridge: dict[str, Any]) -> None:
    """Strictly validate bridge.json fields consumed by capability profile and reconciliation."""
    if bridge.get("bridge_version") != 1:
        raise ValueError("bridge.json: /bridge_version must be 1")
    business = bridge.get("business")
    if not isinstance(business, dict) or not _nonempty_str(business.get("name")):
        raise ValueError("bridge.json: /business.name must be a non-empty string")
    if type(business.get("test_business")) is not bool:
        raise ValueError("bridge.json: /business.test_business must be a boolean")
    if bridge.get("implementation") not in ("in_app", "adapter"):
        raise ValueError("bridge.json: /implementation must be 'in_app' or 'adapter'")
    if not isinstance(bridge.get("signin"), dict):
        raise ValueError("bridge.json: /signin must be an object")
    ops = bridge.get("operations")
    if not isinstance(ops, list):
        raise ValueError("bridge.json: /operations must be an array")
    for idx, op in enumerate(ops):
        if not isinstance(op, dict) or not _nonempty_str(op.get("name")) or not _nonempty_str(op.get("status")):
            raise ValueError(f"bridge.json: /operations/{idx} must be an object with name and status")
        if not isinstance(op.get("from_actions"), list):
            raise ValueError(f"bridge.json: /operations/{idx}/from_actions must be an array")
        if "existing_code" in op and not isinstance(op.get("existing_code"), list):
            raise ValueError(f"bridge.json: /operations/{idx}/existing_code must be an array")
    not_built = bridge.get("not_built")
    if not isinstance(not_built, list):
        raise ValueError("bridge.json: /not_built must be an array")
    for idx, nb in enumerate(not_built):
        if not isinstance(nb, dict) or not _nonempty_str(nb.get("action")) or not _nonempty_str(nb.get("mark")):
            raise ValueError(f"bridge.json: /not_built/{idx} must be an object with action and mark")
    open_blocking = bridge.get("open_blocking")
    if not isinstance(open_blocking, list) or not all(_nonempty_str(item) for item in open_blocking):
        raise ValueError("bridge.json: /open_blocking must be an array of non-empty strings")


def _load_survey_endpoints(directory: Path) -> set[tuple[str, str]]:
    """Extract canonical (domain, path) endpoints grounded in survey/findings.jsonl if present."""
    endpoints: set[tuple[str, str]] = set()
    findings_path = directory / "survey" / "findings.jsonl"
    if not findings_path.is_file():
        return endpoints
    for line in findings_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        candidates: list[str] = []
        for key in ("url", "endpoint", "source", "where"):
            val = row.get(key)
            if isinstance(val, str):
                candidates.append(val)
            elif isinstance(val, list):
                candidates.extend(item for item in val if isinstance(item, str))
        for item in candidates:
            hp = canonical_host_and_path(item.strip())
            if hp is not None:
                endpoints.add(hp)
    return endpoints


def _journey_sort_key(journey_id: str) -> tuple[int, str]:
    if journey_id in CANONICAL_JOURNEY_ORDER:
        return (CANONICAL_JOURNEY_ORDER.index(journey_id), journey_id)
    return (len(CANONICAL_JOURNEY_ORDER), journey_id)


def _infer_journey_id(action_row: dict[str, Any]) -> str:
    text = str(action_row.get("action", "")).lower()
    if any(word in text for word in ("cancel", "refund", "void")):
        return "cancel"
    if any(word in text for word in ("change", "reschedule", "modify", "move", "update")):
        return "change"
    if any(word in text for word in ("book", "reserve", "schedule", "appointment")):
        return "book"
    slug = re.sub(r"[^a-z0-9]+", "_", str(action_row.get("id", "action")).lower()).strip("_")
    return slug if slug and slug[0].isalpha() else f"journey_{slug or 'item'}"


def _default_interface_kind(action_row: dict[str, Any]) -> str:
    reached = action_row.get("reached_today")
    who = action_row.get("who")
    if reached == "staff only" or who == "staff":
        return "staff_handoff"
    if reached == "api":
        return "existing_api"
    if who == "anyone":
        return "signed_out_web"
    return "authenticated_web"


def _is_auth_active_grounded(
    kind: str,
    auth_mechanism: str,
    matched_actions: list[dict[str, Any]],
    inventory_signin: dict[str, Any],
    bridge: dict[str, Any] | None,
) -> bool:
    """Verify whether an auth_active=true claim is backed by inventory/bridge evidence."""
    if kind in ("signed_out_web", "staff_handoff") or auth_mechanism in ("none", "staff_channel"):
        return False
    if not matched_actions:
        return False
    has_signed_in_action = any(a.get("who") == "signed-in customer" for a in matched_actions)
    if not has_signed_in_action:
        return False

    method_text = str(inventory_signin.get("method") or "").lower()
    signin_where = [w for w in (inventory_signin.get("where") or []) if _nonempty_str(w)]
    can_grant_limited = inventory_signin.get("can_grant_limited_access") is True

    if auth_mechanism == "oauth2":
        return can_grant_limited and bool(signin_where) and ("oauth" in method_text)
    if auth_mechanism == "api_key":
        return (
            can_grant_limited
            and bool(signin_where)
            and any(tok in method_text for tok in ("api key", "api_key", "token", "bearer"))
        )
    if auth_mechanism == "poppy_session":
        return (
            kind == "existing_mcp"
            and bridge is not None
            and can_grant_limited
            and not (bridge.get("open_blocking") or [])
        )
    if auth_mechanism == "session_cookie":
        return (
            kind == "authenticated_web"
            and bool(signin_where)
            and any(tok in method_text for tok in ("session", "cookie", "password", "login", "web", "email"))
        )
    return False


def _collect_grounded_endpoints(
    matched_actions: list[dict[str, Any]],
    bridge: dict[str, Any] | None,
    survey_endpoints: set[tuple[str, str]],
) -> set[tuple[str, str]]:
    """Collect canonical (domain, path) pairs grounded in inventory, bridge, or survey."""
    grounded = set(survey_endpoints)
    matched_ids = {a["id"] for a in matched_actions}
    for action in matched_actions:
        for ref in action.get("where") or []:
            if isinstance(ref, str):
                hp = canonical_host_and_path(ref.strip())
                if hp is not None:
                    grounded.add(hp)
    if bridge is not None and matched_ids:
        for op in bridge.get("operations") or []:
            if isinstance(op, dict) and matched_ids & set(op.get("from_actions") or []):
                for ref in op.get("existing_code") or []:
                    if isinstance(ref, str):
                        hp = canonical_host_and_path(ref.strip())
                        if hp is not None:
                            grounded.add(hp)
    return grounded


def _ground_interface(
    raw_iface: dict[str, Any],
    jid: str,
    idx: int,
    matched_actions: list[dict[str, Any]],
    matched_marks: list[dict[str, Any]],
    bridge: dict[str, Any] | None,
    survey_endpoints: set[tuple[str, str]],
    merchant_contact: dict[str, str],
    inventory_signin: dict[str, Any],
    redactions: list[dict[str, str]],
    notes: list[str],
    web_page_endpoints: frozenset[tuple[str, str]] = frozenset(),
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Validate and ground one candidate interface -> (clean_interface, opaque_rejection_trace)."""
    iface_id = f"{jid}:iface:{idx}"
    kind = raw_iface.get("kind")
    if kind not in INTERFACE_KINDS:
        return None, {
            "candidate_index": idx,
            "interface_id": iface_id,
            "kind": "unrecognized",
            "decision": "rejected",
            "reason": "invalid_interface_kind",
        }

    # Strict Python boolean validation (rejects "false", "true", 0, 1).
    auth_active = _require_bool(
        raw_iface.get("auth_active"),
        f"journeys.{jid}.interfaces[{idx}].auth_active",
        default=False,
    )
    auth_mech = raw_iface.get("auth_mechanism", "none")
    if auth_mech not in AUTH_MECHANISMS:
        raise ValueError(f"journeys.{jid}.interfaces[{idx}].auth_mechanism: invalid value {auth_mech!r}")

    raw_url = raw_iface.get("url")
    url_str = raw_url.strip() if _nonempty_str(raw_url) else None

    def _reject(reason: str) -> tuple[None, dict[str, Any]]:
        trace: dict[str, Any] = {
            "candidate_index": idx,
            "interface_id": iface_id,
            "kind": kind,
            "decision": "rejected",
            "reason": reason,
        }
        if url_str is not None:
            trace["url_sha256_prefix"] = opaque_url_digest(url_str)
        return None, trace

    # First check URL safety so admin/private/unsafe URLs are always flagged cleanly.
    canon_url: str | None = None
    if url_str is not None:
        canon_url, url_reason = normalize_public_url(
            url_str,
            allow_tel=(kind == "staff_handoff"),
            allow_fragment=False,
        )
        if canon_url is None:
            return _reject(url_reason)
    elif kind != "staff_handoff":
        return _reject("missing_public_url_for_non_staff_interface")

    # Interface must be grounded in at least one inventory action and allowed by map.json.
    if not matched_actions:
        return _reject("ungrounded_interface_no_inventory_action")
    marks = {row.get("mark") for row in matched_marks}
    if not marks or marks == {"not_offered"}:
        return _reject("rejected_map_not_offered")

    # Ground per action: only actions that map.json permits (marked, not not_offered)
    # and whose channel/audience fits this interface kind can vouch for it.
    mark_by_action = {row.get("id"): row.get("mark") for row in matched_marks}

    def _kind_fits(action: dict[str, Any]) -> bool:
        reached = action.get("reached_today")
        if kind in ("existing_mcp", "existing_api"):
            return reached == "api"
        if kind == "signed_out_web":
            return reached in ("page", "api") and action.get("who") == "anyone"
        if kind == "authenticated_web":
            return reached in ("page", "api") and action.get("who") != "staff"
        return reached == "staff only" or mark_by_action.get(action.get("id")) == "hand_off"

    permitted = [
        a for a in matched_actions
        if mark_by_action.get(a.get("id")) not in (None, "not_offered")
    ]
    if not permitted:
        return _reject("rejected_map_not_offered")
    eligible = [a for a in permitted if _kind_fits(a)]
    if not eligible:
        return _reject("ungrounded_interface_kind_mismatch")

    # Endpoint URL grounding per interface, using only eligible actions' evidence.
    grounding_actions = eligible
    if canon_url is not None:
        if kind == "staff_handoff" and canon_url.startswith("tel:"):
            approved_phone = merchant_contact.get("phone")
            if not approved_phone or canon_url != f"tel:{approved_phone}":
                return _reject("ungrounded_staff_contact_target")
        else:
            hp = canonical_host_and_path(canon_url)
            if hp is None:
                return _reject("ungrounded_interface_endpoint")
            vouching = [
                a for a in eligible
                if hp in _collect_grounded_endpoints([a], bridge, set())
            ]
            contact_hp = (
                canonical_host_and_path(merchant_contact["url"]) if merchant_contact.get("url") else None
            )
            if vouching:
                grounding_actions = vouching
            elif hp in survey_endpoints or (kind == "staff_handoff" and hp == contact_hp):
                grounding_actions = eligible
            else:
                return _reject("ungrounded_interface_endpoint")
            # A URL declared or observed as a web page is never also an API/MCP endpoint.
            if kind in ("existing_mcp", "existing_api") and hp in web_page_endpoints:
                return _reject("endpoint_declared_as_web_page")

    # Ground auth_active=true claim; fail closed / downgrade if ungrounded.
    if auth_active and not _is_auth_active_grounded(kind, auth_mech, grounding_actions, inventory_signin, bridge):
        auth_active = False
        notes.append(
            f"auth_active_downgraded:{jid}:iface:{idx}: ungrounded {auth_mech} auth claim downgraded to false."
        )

    raw_desc = str(raw_iface.get("description") or f"{kind} interface for {jid}.").strip()
    clean_desc = scan_and_redact_text(raw_desc, f"journeys.{jid}.interfaces[{idx}].description", redactions)

    return {
        "kind": kind,
        "url": canon_url,
        "description": clean_desc,
        "auth_active": auth_active,
        "auth_mechanism": auth_mech,
        "source_action_ids": [a["id"] for a in grounding_actions],
    }, None


def _derive_status(
    requested_status: str | None,
    matched_actions: list[dict[str, Any]],
    matched_marks: list[dict[str, Any]],
    referenced_decisions: list[dict[str, Any]],
    interfaces: list[dict[str, Any]],
) -> str:
    # Fail-closed: unknown confidence or open/pending governing decisions stay unknown.
    if any(action.get("confidence") == "unknown" for action in matched_actions):
        return "unknown"
    if any(dec.get("status") in ("open", "pending") for dec in referenced_decisions):
        return "unknown"

    # Enforce map.json restrictions BEFORE requested_status so approvals cannot upgrade restricted journeys.
    marks = {row.get("mark") for row in matched_marks}
    if matched_actions:
        if not marks:
            return "unknown"
        if marks == {"not_offered"}:
            return "unsupported"
        if "not_offered" in marks and requested_status in (None, "supported"):
            return "unsupported"
        if all(action.get("reached_today") == "staff only" or action.get("who") == "staff" for action in matched_actions):
            if requested_status in ("intentional_human_handoff", "unsupported", "unknown"):
                return requested_status
            return "intentional_human_handoff"
    else:
        # No inventory actions: cannot claim supported or intentional_human_handoff.
        if requested_status in ("unsupported", "unknown"):
            return requested_status
        return "unknown"

    if requested_status in JOURNEY_STATUSES:
        if requested_status == "supported" and not interfaces:
            return "unknown"
        return requested_status

    if interfaces and all(iface.get("kind") == "staff_handoff" for iface in interfaces):
        return "intentional_human_handoff"
    if any(iface.get("kind") in ("signed_out_web", "authenticated_web", "existing_api", "existing_mcp")
           for iface in interfaces):
        return "supported"
    return "unknown"


def _derive_verification_level(
    requested_level: str | None,
    mode: str,
    matched_actions: list[dict[str, Any]],
    inspected_urls: list[str],
    downgrade_notes: list[str],
    *,
    jid: str = "",
) -> str:
    # Component 1 alone NEVER accepts self-asserted independently_completed.
    if requested_level == "independently_completed":
        label = f"journey '{jid}'" if jid else "journey"
        raise ValueError(
            f"{label}: verification_level 'independently_completed' cannot be self-asserted without "
            "a validated external verification_result bound to this profile."
        )

    has_observed_evidence = (
        (mode == "code" and bool(matched_actions) and all(a.get("confidence") == "read" for a in matched_actions))
        or bool(inspected_urls)
    )
    if requested_level == "observed":
        if has_observed_evidence:
            return "observed"
        downgrade_notes.append(
            "verification_level_downgraded_to_declared: no code read or inspected public URL evidence."
        )
        return "declared"
    if requested_level == "declared":
        return "declared"
    if requested_level is not None:
        raise ValueError(f"invalid verification_level {requested_level!r}")
    return "observed" if has_observed_evidence else "declared"


def _build_requirements(
    spec: dict[str, Any],
    jid: str,
    matched_actions: list[dict[str, Any]],
    merchant_contact: dict[str, str],
    status: str,
    redactions: list[dict[str, str]],
    matched_marks: list[dict[str, Any]] | None = None,
    interfaces: list[dict[str, Any]] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    raw_terms = spec.get("material_terms") if isinstance(spec.get("material_terms"), dict) else {}
    material_terms = {
        key: scan_and_redact_text(
            str(raw_terms[key]).strip() if _nonempty_str(raw_terms.get(key)) else "unknown",
            f"journeys.{jid}.requirements.material_terms.{key}",
            redactions,
        )
        for key in MATERIAL_TERM_KEYS
    }

    inputs = [
        scan_and_redact_text(str(item).strip(), f"journeys.{jid}.requirements.inputs[{i}]", redactions)
        for i, item in enumerate(spec.get("inputs") or [])
        if _nonempty_str(item)
    ]

    raw_identity = spec.get("identity") if isinstance(spec.get("identity"), dict) else {}
    if raw_identity:
        ident_req = _require_bool(
            raw_identity.get("required"),
            f"journeys.{jid}.identity.required",
            default=False,
        )
        identity = {
            "required": ident_req,
            "kind": raw_identity.get("kind") if raw_identity.get("kind") in IDENTITY_KINDS else "none",
            "details": scan_and_redact_text(
                str(raw_identity.get("details") or "See merchant requirements.").strip(),
                f"journeys.{jid}.requirements.identity.details",
                redactions,
            ),
        }
    else:
        signed_in = any(a.get("who") == "signed-in customer" for a in matched_actions)
        staff_only = status == "intentional_human_handoff"
        identity = {
            "required": signed_in or staff_only,
            "kind": "staff_verified" if staff_only else ("customer_account" if signed_in else "guest_contact"),
            "details": (
                "Staff verifies customer booking details directly."
                if staff_only
                else (
                    "Existing customer sign-in required."
                    if signed_in
                    else "Customer name and contact details collected at booking."
                )
            ),
        }

    raw_consent = (
        spec.get("consent_write_approval")
        if isinstance(spec.get("consent_write_approval"), dict)
        else {}
    )
    if raw_consent:
        consent_req = _require_bool(
            raw_consent.get("required"),
            f"journeys.{jid}.consent_write_approval.required",
            default=True,
        )
        consent = {
            "required": consent_req,
            "mechanism": (
                raw_consent.get("mechanism")
                if raw_consent.get("mechanism") in CONSENT_MECHANISMS
                else "unknown"
            ),
            "notes": scan_and_redact_text(
                str(raw_consent.get("notes") or "Confirm exact terms before committing.").strip(),
                f"journeys.{jid}.requirements.consent_write_approval.notes",
                redactions,
            ),
        }
    else:
        writes = any(bool(a.get("changes")) or a.get("money") != "none" for a in matched_actions)
        if status == "intentional_human_handoff":
            mechanism = "staff_confirmation"
            notes_text = "Handled directly by staff; assistant hands off without writing."
        elif status in ("unsupported", "unknown"):
            mechanism = "unknown"
            notes_text = "Write approval path is unconfirmed or unavailable."
        elif writes:
            mechanism = "explicit_human_approval"
            notes_text = "Requires explicit human confirmation of exact material terms before committing."
        else:
            mechanism = "none_read_only"
            notes_text = "Read-only lookup with no state change."
        consent = {
            "required": writes or status == "intentional_human_handoff",
            "mechanism": mechanism,
            "notes": notes_text,
        }

    # The enablement map and inventory decide whether a write needs confirmation;
    # approvals text cannot switch it off.
    needs_confirmation = (
        any(row.get("mark") == "needs_approval" for row in (matched_marks or []))
        or any(bool(a.get("changes")) or a.get("money") not in (None, "none") for a in matched_actions)
    )
    if needs_confirmation and status in ("supported", "intentional_human_handoff") and not consent["required"]:
        consent = {
            "required": True,
            "mechanism": (
                "staff_confirmation" if status == "intentional_human_handoff" else "explicit_human_approval"
            ),
            "notes": "Requires explicit human confirmation of exact material terms before committing.",
        }
        if notes is not None:
            notes.append(
                f"consent_required_restored:{jid}: map/inventory require confirmation; "
                "approvals cannot disable it."
            )

    # Require explicitly merchant-approved public contact text for staff fallback;
    # NEVER promote internal decisions.json notes to customer-facing staff instructions.
    raw_fallback = spec.get("staff_fallback") if isinstance(spec.get("staff_fallback"), dict) else {}
    if raw_fallback:
        fb_avail = _require_bool(
            raw_fallback.get("available"),
            f"journeys.{jid}.staff_fallback.available",
            default=False,
        )
        raw_target = raw_fallback.get("target") if _nonempty_str(raw_fallback.get("target")) else None
        clean_target: str | None = None
        if raw_target is not None:
            canon_t, reason = normalize_public_url(raw_target.strip(), allow_tel=True, allow_fragment=False)
            if canon_t is not None:
                # A fallback target must be the approved contact or one of this journey's grounded interfaces.
                approved_targets = {
                    iface.get("url") for iface in (interfaces or []) if iface.get("url")
                }
                if _nonempty_str(merchant_contact.get("phone")):
                    approved_targets.add(f"tel:{merchant_contact['phone']}")
                if _nonempty_str(merchant_contact.get("url")):
                    approved_targets.add(merchant_contact["url"])
                if canon_t not in approved_targets:
                    canon_t, reason = None, "ungrounded_staff_contact_target"
            if canon_t is not None:
                clean_target = canon_t
            else:
                redactions.append({
                    "source_field": f"journeys.{jid}.requirements.staff_fallback.target",
                    "rule": reason,
                    "action": "dropped_unsafe_url",
                })
        fallback_notes = scan_and_redact_text(
            str(raw_fallback.get("notes") or "Contact merchant staff.").strip(),
            f"journeys.{jid}.requirements.staff_fallback.notes",
            redactions,
        )
        fallback = {
            "available": fb_avail,
            "channel": str(raw_fallback.get("channel") or "none").strip(),
            "target": clean_target,
            "notes": fallback_notes,
        }
    else:
        phone = merchant_contact.get("phone")
        contact_url = merchant_contact.get("url")
        hours = merchant_contact.get("hours")
        target = f"tel:{phone}" if _nonempty_str(phone) else (contact_url if _nonempty_str(contact_url) else None)
        channel = "phone" if _nonempty_str(phone) else ("contact_page" if _nonempty_str(contact_url) else "none")
        if target and hours:
            default_notes = f"Contact merchant staff ({hours})."
        elif target:
            default_notes = "Contact merchant staff during business hours."
        else:
            default_notes = "No merchant-approved public staff contact recorded."
        fallback = {
            "available": target is not None,
            "channel": channel,
            "target": target,
            "notes": default_notes,
        }

    return {
        "inputs": inputs,
        "material_terms": material_terms,
        "identity": identity,
        "consent_write_approval": consent,
        "staff_fallback": fallback,
    }


def _build_public_visibility(raw_vis: Any, jid: str, redactions: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(raw_vis, dict):
        return {
            "approved_for_public_disclosure": False,
            "approved_by": None,
            "approved_at": None,
            "reason": "Awaiting explicit merchant public disclosure approval.",
        }
    approved = _require_bool(
        raw_vis.get("approved_for_public_disclosure"),
        f"journeys.{jid}.public_visibility.approved_for_public_disclosure",
        default=False,
    )
    approved_by = raw_vis.get("approved_by").strip() if _nonempty_str(raw_vis.get("approved_by")) else None
    approved_at = raw_vis.get("approved_at").strip() if _nonempty_str(raw_vis.get("approved_at")) else None
    reason = scan_and_redact_text(
        raw_vis.get("reason").strip()
        if _nonempty_str(raw_vis.get("reason"))
        else ("Approved by merchant." if approved else "Withheld from public disclosure."),
        f"journeys.{jid}.public_visibility.reason",
        redactions,
    )
    if approved and (not approved_by or not _is_iso_datetime(approved_at)):
        return {
            "approved_for_public_disclosure": False,
            "approved_by": None,
            "approved_at": None,
            "reason": "Incomplete approval metadata (requires approved_by and ISO-8601 UTC approved_at).",
        }
    return {
        "approved_for_public_disclosure": approved,
        "approved_by": approved_by if approved else None,
        "approved_at": approved_at if approved else None,
        "reason": reason,
    }


def build_capability_profile_with_audit(
    directory: Path,
    *,
    approvals_path: Path | None = None,
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    """Build deterministic internal capability profile + sanitized build audit."""
    notes: list[str] = []
    build_redactions: list[dict[str, str]] = []
    build_rejected_interfaces: dict[str, list[dict[str, Any]]] = {}
    candidate_interface_count = 0
    source_inputs: dict[str, dict[str, Any]] = {}

    def _load_required(name: str) -> dict[str, Any]:
        path = directory / name
        raw = path.read_bytes()
        source_inputs[name] = {"present": True, "sha256": sha256_bytes(raw)}
        data = read_json_strict(path)
        if not isinstance(data, dict):
            raise ValueError(f"{name} must be a JSON object")
        return data

    def _load_optional(path: Path, key: str) -> dict[str, Any] | None:
        if not path.is_file():
            source_inputs[key] = {"present": False, "sha256": None}
            return None
        raw = path.read_bytes()
        source_inputs[key] = {"present": True, "sha256": sha256_bytes(raw)}
        data = read_json_strict(path)
        if not isinstance(data, dict):
            raise ValueError(f"{key} must be a JSON object")
        return data

    inventory = _load_required("inventory.json")
    decisions_doc = _load_required("decisions.json")
    enablement = _load_required("map.json")
    bridge = _load_optional(directory / "bridge.json", "bridge.json")
    if bridge is not None:
        _validate_consumed_bridge(bridge)

    resolved_approvals_path = approvals_path or (directory / "disclosure-approvals.json")
    approvals = _load_optional(resolved_approvals_path, "disclosure-approvals.json")

    survey_findings_path = directory / "survey" / "findings.jsonl"
    if survey_findings_path.is_file():
        source_inputs["survey/findings.jsonl"] = {
            "present": True,
            "sha256": sha256_bytes(survey_findings_path.read_bytes()),
        }
    survey_endpoints = _load_survey_endpoints(directory)

    actions_by_id = {
        row["id"]: row
        for row in (inventory.get("actions") or [])
        if isinstance(row, dict) and _nonempty_str(row.get("id"))
    }
    marks_by_id = {
        row["id"]: row
        for row in (enablement.get("actions") or [])
        if isinstance(row, dict) and _nonempty_str(row.get("id"))
    }
    decisions_by_id = {
        row["id"]: row
        for row in (decisions_doc.get("decisions") or [])
        if isinstance(row, dict) and _nonempty_str(row.get("id"))
    }
    inventory_signin = inventory.get("signin") if isinstance(inventory.get("signin"), dict) else {}

    approvals_merchant = (approvals or {}).get("merchant") or {}
    if not isinstance(approvals_merchant, dict):
        raise ValueError("disclosure-approvals.json: /merchant must be an object")

    raw_merchant_name = (
        approvals_merchant.get("name")
        or ((bridge or {}).get("business") or {}).get("name")
        or "Unnamed Merchant"
    )
    merchant_name = scan_and_redact_text(str(raw_merchant_name).strip(), "merchant.name", build_redactions)

    # Never fabricate unconfigured.invalid! Leave origin null when missing or rejected.
    raw_origin = approvals_merchant.get("origin")
    merchant_origin: str | None = None
    origin_error_code: str | None = None
    if raw_origin is None or (isinstance(raw_origin, str) and not raw_origin.strip()):
        origin_error_code = "missing_serving_origin"
    else:
        norm_origin, _, origin_err = normalize_public_origin(raw_origin)
        if norm_origin and not origin_err:
            merchant_origin = norm_origin
        else:
            origin_error_code = "invalid_serving_origin"
            build_redactions.append({
                "source_field": "merchant.origin",
                "rule": "invalid_serving_origin",
                "action": "dropped_unsafe_url",
            })

    merchant_contact: dict[str, str] = {}
    if isinstance(approvals_merchant.get("contact"), dict):
        for key in ("phone", "hours"):
            val = approvals_merchant["contact"].get(key)
            if _nonempty_str(val):
                merchant_contact[key] = scan_and_redact_text(
                    val.strip(), f"merchant.contact.{key}", build_redactions
                )
        raw_contact_url = approvals_merchant["contact"].get("url")
        if _nonempty_str(raw_contact_url):
            canon_contact_url, reason = normalize_public_url(
                raw_contact_url.strip(), allow_tel=False, allow_fragment=False
            )
            if canon_contact_url is not None:
                merchant_contact["url"] = canon_contact_url
            else:
                build_redactions.append({
                    "source_field": "merchant.contact.url",
                    "rule": reason,
                    "action": "dropped_unsafe_url",
                })

    raw_desk = approvals_merchant.get("desk_discovery") if isinstance(approvals_merchant.get("desk_discovery"), dict) else {}
    has_act_desk = _require_bool(
        raw_desk.get("has_act_desk"),
        "merchant.desk_discovery.has_act_desk",
        default=False,
    )
    desk_origin: str | None = None
    if _nonempty_str(raw_desk.get("desk_origin")):
        norm_do, _, do_err = normalize_public_origin(raw_desk["desk_origin"].strip())
        if norm_do and not do_err:
            desk_origin = norm_do
        else:
            build_redactions.append({
                "source_field": "merchant.desk_discovery.desk_origin",
                "rule": "rejected_unsafe_desk_origin",
                "action": "dropped_unsafe_url",
            })
    desk_mcp_url: str | None = None
    if _nonempty_str(raw_desk.get("desk_mcp_url")):
        canon_dm, dm_reason = normalize_public_url(
            raw_desk["desk_mcp_url"].strip(), allow_tel=False, allow_fragment=False
        )
        if canon_dm is not None:
            desk_mcp_url = canon_dm
        else:
            build_redactions.append({
                "source_field": "merchant.desk_discovery.desk_mcp_url",
                "rule": dm_reason,
                "action": "dropped_unsafe_url",
            })

    bridge_open_blocking = [
        str(item).strip()
        for item in ((bridge or {}).get("open_blocking") or [])
        if _nonempty_str(item)
    ]
    desk_discovery = {
        "has_act_desk": has_act_desk,
        "desk_origin": desk_origin,
        "desk_mcp_url": desk_mcp_url,
        "bridge_present": bridge is not None,
        "bridge_open_blocking": bridge_open_blocking,
    }

    merchant: dict[str, Any] = {
        "name": merchant_name,
        "origin": merchant_origin,
        "source_mode": inventory.get("mode", "docs"),
        "read_at": scan_and_redact_text(
            str(inventory.get("read_at", "")).strip() or "unspecified",
            "merchant.read_at",
            build_redactions,
        ),
        "desk_discovery": desk_discovery,
    }
    if merchant_contact:
        merchant["contact"] = merchant_contact

    approval_journeys = (approvals or {}).get("journeys")
    journey_specs: dict[str, dict[str, Any]] = {}
    if isinstance(approval_journeys, dict) and approval_journeys:
        for jid, spec in approval_journeys.items():
            if isinstance(spec, dict) and JOURNEY_ID_RE.fullmatch(str(jid)):
                journey_specs[str(jid)] = spec
    else:
        grouped: dict[str, list[str]] = {}
        for action_id, action_row in actions_by_id.items():
            jid = _infer_journey_id(action_row)
            grouped.setdefault(jid, []).append(action_id)
        for jid, action_ids in grouped.items():
            journey_specs[jid] = {"action_ids": action_ids}

    journeys: list[dict[str, Any]] = []
    mode = str(inventory.get("mode", "docs"))

    # Every URL declared or observed as a customer web page, across all journeys.
    web_page_endpoints: set[tuple[str, str]] = set()
    for spec in journey_specs.values():
        page_urls = [u for u in (spec.get("inspected_urls") or []) if _nonempty_str(u)]
        for raw_iface in spec.get("interfaces") or []:
            if isinstance(raw_iface, dict) and raw_iface.get("kind") in ("signed_out_web", "authenticated_web"):
                if _nonempty_str(raw_iface.get("url")):
                    page_urls.append(raw_iface["url"])
        for raw_url in page_urls:
            hp = canonical_host_and_path(raw_url.strip())
            if hp is not None:
                web_page_endpoints.add(hp)

    for jid in sorted(journey_specs, key=_journey_sort_key):
        spec = journey_specs[jid]
        requested_action_ids = [str(aid).strip() for aid in (spec.get("action_ids") or []) if _nonempty_str(aid)]
        matched_actions = [actions_by_id[aid] for aid in requested_action_ids if aid in actions_by_id]
        matched_action_ids = {a["id"] for a in matched_actions}
        matched_marks = [marks_by_id[aid] for aid in requested_action_ids if aid in marks_by_id]

        # Only attach decisions that genuinely govern matched_actions (never let an
        # unrelated decision ID like OH-09 authorize an actionless journey).
        decision_ids: list[str] = []
        for mark_row in matched_marks:
            for ref in mark_row.get("decisions") or []:
                if ref != "scan" and ref in decisions_by_id and ref not in decision_ids:
                    decision_ids.append(ref)
        if matched_action_ids:
            for ref in spec.get("decision_ids") or []:
                if ref in decisions_by_id and ref not in decision_ids:
                    dec = decisions_by_id[ref]
                    act_decs = dec.get("action_decisions")
                    if isinstance(act_decs, dict) and act_decs:
                        if matched_action_ids & set(act_decs):
                            decision_ids.append(ref)
                    else:
                        decision_ids.append(ref)
        referenced_decisions = [decisions_by_id[did] for did in decision_ids]

        # Build concrete source_evidence[] without copying internal decision notes.
        source_evidence: list[dict[str, Any]] = []
        for action in matched_actions:
            aid = action["id"]
            safe_where: list[str] = []
            for ref in action.get("where") or []:
                if isinstance(ref, str) and ref.strip():
                    ref_clean = scan_and_redact_text(
                        ref.strip(), f"journeys.{jid}.source_evidence.{aid}.where", build_redactions
                    )
                    safe_where.append(ref_clean)
            where_str = ", ".join(safe_where)
            source_evidence.append({
                "evidence_id": f"EV-{aid}-INV",
                "source_file": "inventory.json",
                "ref": f"{aid} ({where_str})" if where_str else aid,
                "source_digest": source_inputs["inventory.json"]["sha256"],
                "summary": scan_and_redact_text(
                    f"{action['action']} (who={action['who']}, reached_today={action['reached_today']}, "
                    f"confidence={action['confidence']}).",
                    f"journeys.{jid}.source_evidence.{aid}.summary",
                    build_redactions,
                ),
            })
        for mark_row in matched_marks:
            aid = mark_row["id"]
            source_evidence.append({
                "evidence_id": f"EV-{aid}-MAP",
                "source_file": "map.json",
                "ref": f"{aid} (mark={mark_row['mark']})",
                "source_digest": source_inputs["map.json"]["sha256"],
                "summary": scan_and_redact_text(
                    str(mark_row.get("reason") or f"Marked {mark_row['mark']} in enablement map.").strip(),
                    f"journeys.{jid}.source_evidence.{aid}.map_summary",
                    build_redactions,
                ),
            })
        for dec in referenced_decisions:
            did = dec["id"]
            # Keep internal decision notes local; never copy dec["note"] into profile evidence.
            found_text = str(dec.get("found") or "").strip()
            summary = f"{found_text}" if found_text else f"Decision {did} recorded ({dec['status']})."
            source_evidence.append({
                "evidence_id": f"EV-DEC-{did}",
                "source_file": "decisions.json",
                "ref": f"{did} (status={dec['status']})",
                "source_digest": source_inputs["decisions.json"]["sha256"],
                "summary": scan_and_redact_text(
                    summary, f"journeys.{jid}.source_evidence.{did}.summary", build_redactions
                ),
            })
        if bridge is not None and matched_actions:
            for op in bridge.get("operations") or []:
                if isinstance(op, dict) and matched_action_ids & set(op.get("from_actions") or []):
                    source_evidence.append({
                        "evidence_id": f"EV-BRIDGE-OP-{op['name']}",
                        "source_file": "bridge.json",
                        "ref": f"operations.{op['name']} (status={op['status']})",
                        "source_digest": source_inputs["bridge.json"]["sha256"],
                        "summary": scan_and_redact_text(
                            str(op.get("description") or op["name"]).strip(),
                            f"journeys.{jid}.source_evidence.bridge_op.{op['name']}",
                            build_redactions,
                        ),
                    })
            for nb in bridge.get("not_built") or []:
                if isinstance(nb, dict) and nb.get("action") in matched_action_ids:
                    source_evidence.append({
                        "evidence_id": f"EV-BRIDGE-NB-{nb['action']}",
                        "source_file": "bridge.json",
                        "ref": f"not_built.{nb['action']} (mark={nb['mark']})",
                        "source_digest": source_inputs["bridge.json"]["sha256"],
                        "summary": scan_and_redact_text(
                            str(nb.get("why") or "Deferred to approval chapter.").strip(),
                            f"journeys.{jid}.source_evidence.bridge_nb.{nb['action']}",
                            build_redactions,
                        ),
                    })

        # Validate inspected_urls strictly before adding to evidence.
        inspected_urls: list[str] = []
        for idx, raw_url in enumerate(spec.get("inspected_urls") or [], start=1):
            if _nonempty_str(raw_url):
                canon_inspected, reason = normalize_public_url(
                    raw_url.strip(), allow_tel=False, allow_fragment=True
                )
                if canon_inspected is None:
                    build_redactions.append({
                        "source_field": f"journeys.{jid}.inspected_urls[{idx - 1}]",
                        "rule": reason,
                        "action": "dropped_unsafe_url",
                    })
                    continue
                inspected_urls.append(canon_inspected)
                source_evidence.append({
                    "evidence_id": f"EV-URL-{jid.upper()}-{idx}",
                    "source_file": "inspected_url",
                    "ref": canon_inspected,
                    "source_digest": sha256_bytes(canon_inspected.encode("utf-8")),
                    "summary": f"Observed public URL for journey '{jid}'.",
                })

        # Ground, validate, and redact candidate interfaces BEFORE persisting internal profile.
        interfaces: list[dict[str, Any]] = []
        rejected_for_journey: list[dict[str, Any]] = []
        if isinstance(spec.get("interfaces"), list):
            for idx, raw_iface in enumerate(spec["interfaces"]):
                if not isinstance(raw_iface, dict):
                    continue
                candidate_interface_count += 1
                clean_iface, rejection = _ground_interface(
                    raw_iface,
                    jid,
                    idx,
                    matched_actions,
                    matched_marks,
                    bridge,
                    survey_endpoints,
                    merchant_contact,
                    inventory_signin,
                    build_redactions,
                    notes,
                    frozenset(web_page_endpoints),
                )
                if clean_iface is not None:
                    interfaces.append(clean_iface)
                elif rejection is not None:
                    rejected_for_journey.append(rejection)
        elif matched_actions:
            for action in matched_actions:
                candidate_interface_count += 1
                kind = _default_interface_kind(action)
                interfaces.append({
                    "kind": kind,
                    "url": None,
                    "description": scan_and_redact_text(
                        str(action.get("action") or f"{jid} action").strip(),
                        f"journeys.{jid}.interfaces.default.description",
                        build_redactions,
                    ),
                    "auth_active": False,
                    "auth_mechanism": "staff_channel" if kind == "staff_handoff" else "none",
                    "source_action_ids": [action["id"]],
                })

        if rejected_for_journey:
            build_rejected_interfaces[jid] = rejected_for_journey

        status = _derive_status(
            spec.get("status"),
            matched_actions,
            matched_marks,
            referenced_decisions,
            interfaces,
        )
        verification_level = _derive_verification_level(
            spec.get("verification_level"),
            mode,
            matched_actions,
            inspected_urls,
            notes,
            jid=jid,
        )
        requirements = _build_requirements(
            spec, jid, matched_actions, merchant_contact, status, build_redactions,
            matched_marks=matched_marks, interfaces=interfaces, notes=notes,
        )
        public_visibility = _build_public_visibility(
            spec.get("public_visibility"), jid, build_redactions
        )

        raw_title = (
            spec.get("title").strip()
            if _nonempty_str(spec.get("title"))
            else (matched_actions[0]["action"].strip() if matched_actions else f"Journey: {jid}")
        )
        title = scan_and_redact_text(raw_title, f"journeys.{jid}.title", build_redactions)

        journeys.append({
            "journey_id": jid,
            "title": title,
            "status": status,
            "interfaces": interfaces,
            "requirements": requirements,
            "source_evidence": source_evidence,
            "verification_level": verification_level,
            "public_visibility": public_visibility,
        })

    profile = {
        "schema_version": SCHEMA_VERSION,
        "artifact_kind": "internal_capability_profile",
        "artifact_sensitivity": INTERNAL_SENSITIVITY,
        "artifact_guarantee": ARTIFACT_GUARANTEE,
        "merchant": merchant,
        "source_inputs": source_inputs,
        "journeys": journeys,
    }
    build_audit = {
        "candidate_interface_count": candidate_interface_count,
        "rejected_interfaces": build_rejected_interfaces,
        "redactions": build_redactions,
        "origin_error_code": origin_error_code,
    }
    return profile, notes, build_audit


def build_capability_profile(
    directory: Path,
    *,
    approvals_path: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Build a deterministic internal capability-profile.json from Component 1 files."""
    profile, notes, _audit = build_capability_profile_with_audit(directory, approvals_path=approvals_path)
    return profile, notes


def render_agent_instructions(public_profile: dict[str, Any]) -> str:
    """Render concise, customer- and assistant-facing plain-language instructions."""
    merchant = public_profile["merchant"]
    origin_text = merchant["origin"] or "Not configured"
    lines = [
        f"# Customer and assistant guide: {merchant['name']}",
        "",
        f"- **Website:** {origin_text}",
        "- **Important notice:** This summary is a merchant declaration only. "
        "It does not prove that any assistant discovered it or completed a live transaction.",
        "- **Discovery note:** Do not assume any assistant auto-discovers this file. "
        "Publish or link it in public help pages or developer docs as needed.",
        "",
    ]

    contact = merchant.get("contact") or {}
    if contact:
        parts = []
        if contact.get("phone"):
            parts.append(f"Phone: {contact['phone']}")
        if contact.get("url"):
            parts.append(f"Contact page: {contact['url']}")
        if contact.get("hours"):
            parts.append(f"Hours: {contact['hours']}")
        lines.extend(("## Contact", "", "- " + " | ".join(parts), ""))

    journeys = public_profile.get("journeys") or []
    lines.extend(("## Available actions", ""))
    if not journeys:
        lines.extend((
            "No publicly approved, evidence-grounded customer actions are currently listed.",
            "",
        ))
        return "\n".join(lines)

    for journey in journeys:
        jid = journey["journey_id"]
        status = journey["status"]
        vlevel = journey["verification_level"]
        status_label = _STATUS_LABELS.get(status, status)
        ver_label = _VERIFICATION_LABELS.get(vlevel, vlevel)
        lines.append(f"### {journey['title']} ({jid})")
        lines.append("")
        lines.append(f"- **Availability:** {status_label} ({ver_label})")

        if status == "supported":
            lines.append("- **How to complete:**")
            for iface in journey["interfaces"]:
                kind_label = _INTERFACE_KIND_LABELS.get(iface["kind"], iface["kind"])
                url_part = f" — {iface['url']}" if iface.get("url") else ""
                if iface.get("auth_active"):
                    auth_part = "customer sign-in required"
                else:
                    auth_part = "no active sign-in claimed"
                lines.append(f"  - {kind_label}{url_part}: {iface['description']} ({auth_part})")
        elif status == "intentional_human_handoff":
            fb = journey["requirements"]["staff_fallback"]
            target_text = f" ({fb['target']})" if fb.get("target") else ""
            lines.append(
                f"- **Staff handoff:** Handled directly by staff via {fb['channel']}{target_text}. "
                f"{fb['notes']}"
            )
        elif status == "unsupported":
            lines.append("- **Notice:** This action is not offered here. Do not invent a workflow or route.")
        else:
            lines.append("- **Notice:** Availability is unconfirmed. Do not guess or assume support.")

        req = journey["requirements"]
        if req["inputs"]:
            lines.append("- **Information needed:** " + ", ".join(req["inputs"]))
        terms = req["material_terms"]
        lines.append(
            "- **Pricing and terms:** "
            f"Price: {terms['price']}; "
            f"Tax and fees: {terms['tax_and_fees']}; "
            f"Deposit: {terms['deposit']}; "
            f"Cancellation and changes: {terms['cancellation_change_policy']}; "
            f"Waivers and eligibility: {terms['waivers_and_eligibility']}"
        )
        ident = req["identity"]
        ident_prefix = "Required" if ident["required"] else "Optional"
        lines.append(f"- **Account / contact check:** {ident_prefix} — {ident['details']}")
        consent = req["consent_write_approval"]
        consent_prefix = "Confirmation required" if consent["required"] else "No confirmation required"
        lines.append(f"- **Before confirming:** {consent_prefix} — {consent['notes']}")
        if status != "intentional_human_handoff":
            fb = req["staff_fallback"]
            if fb["available"]:
                target_text = f" ({fb['target']})" if fb.get("target") else ""
                lines.append(f"- **Need staff help:** {fb['channel']}{target_text} — {fb['notes']}")
            else:
                lines.append(f"- **Need staff help:** Not listed — {fb['notes']}")
        lines.append("")

    return "\n".join(lines)


def _scan_object_strings(
    value: Any,
    path: str,
    errors: list[str],
    *,
    check_emails: bool,
    check_urls: bool,
) -> None:
    if isinstance(value, str):
        for rule in find_text_secrets(value):
            errors.append(f"{path}: contains secret-shaped content ({rule})")
        if check_emails:
            for _ in find_disallowed_emails(value):
                errors.append(f"{path}: contains email outside approved safe domains")
        if check_urls:
            for _url, reason in find_unsafe_embedded_urls(value):
                errors.append(f"{path}: contains unsafe embedded URL ({reason})")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _scan_object_strings(item, f"{path}[{idx}]", errors, check_emails=check_emails, check_urls=check_urls)
    elif isinstance(value, dict):
        for key, item in value.items():
            _scan_object_strings(item, f"{path}.{key}", errors, check_emails=check_emails, check_urls=check_urls)


_PUBLIC_EVIDENCE_SUMMARIES = {
    "inventory.json": "Customer action {ref} is recorded in the merchant inventory.",
    "map.json": "Enablement map entry {ref}.",
    "decisions.json": "Office-hours decision {ref}.",
    "bridge.json": "Bridge specification entry {ref}.",
    "survey/findings.jsonl": "Survey finding {ref}.",
}


def _public_evidence_ref_and_summary(evidence: dict[str, Any]) -> tuple[str, str]:
    """Return an ID-only ref and a fixed-template summary for one non-URL evidence entry."""
    raw_ref = str(evidence.get("ref") or evidence.get("evidence_id") or "").strip()
    source_file = str(evidence.get("source_file") or "")
    if source_file == "inventory.json":
        # Inventory refs carry raw "where" locations after the action ID; keep the ID only.
        ref = raw_ref.split(" (", 1)[0].strip()
    else:
        ref = raw_ref
    template = _PUBLIC_EVIDENCE_SUMMARIES.get(source_file, "Evidence record {ref}.")
    return ref, template.format(ref=ref)


def export_capability_profile(
    internal_profile: dict[str, Any],
    *,
    desk_poppy: dict[str, Any] | None = None,
    desk_poppy_sha256: str | None = None,
    adapter: PoppyAdapter | None = None,
    build_audit: dict[str, Any] | None = None,
    verification_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed export from internal profile -> public artifacts + Poppy draft + trace."""
    internal_errors = validate_capability_profile(
        internal_profile, public=False, verification_result=verification_result
    )
    if internal_errors:
        raise ValueError("internal capability profile failed fail-closed validation: " + "; ".join(internal_errors))

    redactions: list[dict[str, str]] = list((build_audit or {}).get("redactions") or [])
    build_rejected_by_journey: dict[str, list[dict[str, Any]]] = deepcopy(
        (build_audit or {}).get("rejected_interfaces") or {}
    )
    journey_traces: list[dict[str, Any]] = []
    public_journeys: list[dict[str, Any]] = []

    profile_copy = deepcopy(internal_profile)
    merchant = profile_copy["merchant"]
    # Keep internal desk discovery metadata out of the public projection; pass separately to adapter.
    desk_discovery = deepcopy(merchant.pop("desk_discovery", None))

    # Validate merchant origin strictly for public export; never emit invalid origin.
    raw_origin = merchant.get("origin")
    if raw_origin is not None:
        norm_origin, _, origin_err = normalize_public_origin(raw_origin)
        if norm_origin and not origin_err:
            merchant["origin"] = norm_origin
        else:
            merchant["origin"] = None
            redactions.append({
                "source_field": "merchant.origin",
                "rule": "invalid_serving_origin",
                "action": "dropped_unsafe_url",
            })

    # Sanitize merchant name, read_at, and optional contact fields.
    merchant["name"] = scan_and_redact_text(merchant["name"], "merchant.name", redactions)
    merchant["read_at"] = scan_and_redact_text(merchant["read_at"], "merchant.read_at", redactions)
    if "contact" in merchant and isinstance(merchant["contact"], dict):
        sanitized_contact: dict[str, str] = {}
        for key in ("phone", "hours"):
            if _nonempty_str(merchant["contact"].get(key)):
                sanitized_contact[key] = scan_and_redact_text(
                    merchant["contact"][key], f"merchant.contact.{key}", redactions
                )
        if _nonempty_str(merchant["contact"].get("url")):
            canon_cu, reason = normalize_public_url(
                merchant["contact"]["url"], allow_tel=False, allow_fragment=False
            )
            if canon_cu is not None:
                sanitized_contact["url"] = canon_cu
            else:
                redactions.append({
                    "source_field": "merchant.contact.url",
                    "rule": reason,
                    "action": "dropped_unsafe_url",
                })
        if sanitized_contact:
            merchant["contact"] = sanitized_contact
        else:
            merchant.pop("contact", None)

    rejected_interface_count = sum(len(rows) for rows in build_rejected_by_journey.values())

    for journey in profile_copy.get("journeys") or []:
        jid = journey["journey_id"]
        evidence = journey.get("source_evidence") or []
        visibility = journey.get("public_visibility") or {}
        approved = visibility.get("approved_for_public_disclosure") is True
        exclusion_reasons: list[str] = []
        interface_traces: list[dict[str, Any]] = list(build_rejected_by_journey.get(jid) or [])

        if not evidence:
            exclusion_reasons.append("missing_source_evidence")
        if not approved:
            exclusion_reasons.append("not_approved_for_public_disclosure")
        elif not _nonempty_str(visibility.get("approved_by")) or not _is_iso_datetime(visibility.get("approved_at")):
            exclusion_reasons.append("incomplete_disclosure_approval_metadata")

        # Validate interfaces; emit opaque IDs/digests only for rejected or excluded interfaces.
        safe_interfaces: list[dict[str, Any]] = []
        used_indices = {int(row.get("candidate_index", -1)) for row in interface_traces}
        next_free_idx = 0
        for idx, iface in enumerate(journey.get("interfaces") or []):
            while next_free_idx in used_indices:
                next_free_idx += 1
            cand_idx = next_free_idx
            used_indices.add(cand_idx)
            kind = iface.get("kind")
            url = iface.get("url")
            iface_id = f"{jid}:iface:{cand_idx}"
            allow_tel = kind == "staff_handoff"

            if url is None:
                if kind == "staff_handoff":
                    safe_iface = deepcopy(iface)
                    safe_iface["description"] = scan_and_redact_text(
                        safe_iface["description"], f"journeys.{jid}.interfaces[{idx}].description", redactions
                    )
                    safe_interfaces.append(safe_iface)
                    interface_traces.append({
                        "candidate_index": cand_idx,
                        "interface_id": iface_id,
                        "kind": kind,
                        "decision": "exported" if not exclusion_reasons else "excluded_with_journey",
                        "reason": "staff_handoff_without_url",
                    })
                else:
                    rejected_interface_count += 1
                    interface_traces.append({
                        "candidate_index": cand_idx,
                        "interface_id": iface_id,
                        "kind": kind,
                        "decision": "rejected",
                        "reason": "missing_public_url_for_non_staff_interface",
                    })
                continue

            canon_url, url_reason = normalize_public_url(url, allow_tel=allow_tel, allow_fragment=False)
            if canon_url is None:
                rejected_interface_count += 1
                interface_traces.append({
                    "candidate_index": cand_idx,
                    "interface_id": iface_id,
                    "kind": kind,
                    "decision": "rejected",
                    "reason": url_reason,
                    "url_sha256_prefix": opaque_url_digest(url),
                })
                continue

            if not iface.get("source_action_ids"):
                rejected_interface_count += 1
                interface_traces.append({
                    "candidate_index": cand_idx,
                    "interface_id": iface_id,
                    "kind": kind,
                    "decision": "rejected",
                    "reason": "missing_interface_source_evidence",
                    "url_sha256_prefix": opaque_url_digest(canon_url),
                })
                continue

            safe_iface = deepcopy(iface)
            safe_iface["url"] = canon_url
            safe_iface["description"] = scan_and_redact_text(
                safe_iface["description"], f"journeys.{jid}.interfaces[{idx}].description", redactions
            )
            safe_interfaces.append(safe_iface)
            if exclusion_reasons:
                # Never echo excluded/withheld journey URLs in export-trace.json!
                interface_traces.append({
                    "candidate_index": cand_idx,
                    "interface_id": iface_id,
                    "kind": kind,
                    "decision": "excluded_with_journey",
                    "reason": "journey_excluded",
                    "url_sha256_prefix": opaque_url_digest(canon_url),
                })
            else:
                interface_traces.append({
                    "candidate_index": cand_idx,
                    "interface_id": iface_id,
                    "kind": kind,
                    "url": canon_url,
                    "decision": "exported",
                    "reason": url_reason,
                })

        interface_traces.sort(key=lambda row: int(row.get("candidate_index", 0)))

        if journey["status"] == "supported" and not safe_interfaces:
            exclusion_reasons.append("no_valid_public_interface_after_filtering")
            # Scrub any previously recorded 'url' from interface_traces if journey is now excluded!
            for trace_row in interface_traces:
                if "url" in trace_row:
                    trace_row["url_sha256_prefix"] = opaque_url_digest(trace_row.pop("url"))
                    trace_row["decision"] = "excluded_with_journey"

        if exclusion_reasons:
            journey_traces.append({
                "journey_id": jid,
                "source_evidence_ids": [ev["evidence_id"] for ev in evidence],
                "internal_status": journey["status"],
                "internal_verification_level": journey["verification_level"],
                "approved_for_public_disclosure": approved,
                "decision": "excluded",
                "exclusion_reasons": exclusion_reasons,
                "interface_traces": interface_traces,
            })
            continue

        # Redact all prose fields on approved public journey.
        clean_journey = deepcopy(journey)
        clean_journey["interfaces"] = safe_interfaces
        clean_journey["title"] = scan_and_redact_text(clean_journey["title"], f"journeys.{jid}.title", redactions)

        req = clean_journey["requirements"]
        req["inputs"] = [
            scan_and_redact_text(item, f"journeys.{jid}.requirements.inputs[{i}]", redactions)
            for i, item in enumerate(req["inputs"])
        ]
        for term_key in MATERIAL_TERM_KEYS:
            req["material_terms"][term_key] = scan_and_redact_text(
                req["material_terms"][term_key],
                f"journeys.{jid}.requirements.material_terms.{term_key}",
                redactions,
            )
        req["identity"]["details"] = scan_and_redact_text(
            req["identity"]["details"], f"journeys.{jid}.requirements.identity.details", redactions
        )
        req["consent_write_approval"]["notes"] = scan_and_redact_text(
            req["consent_write_approval"]["notes"],
            f"journeys.{jid}.requirements.consent_write_approval.notes",
            redactions,
        )
        req["staff_fallback"]["notes"] = scan_and_redact_text(
            req["staff_fallback"]["notes"],
            f"journeys.{jid}.requirements.staff_fallback.notes",
            redactions,
        )
        if req["staff_fallback"].get("target") is not None:
            canon_t, reason = normalize_public_url(
                req["staff_fallback"]["target"], allow_tel=True, allow_fragment=False
            )
            if canon_t is not None:
                req["staff_fallback"]["target"] = canon_t
            else:
                req["staff_fallback"]["target"] = None
                redactions.append({
                    "source_field": f"journeys.{jid}.requirements.staff_fallback.target",
                    "rule": reason,
                    "action": "dropped_unsafe_url",
                })

        clean_journey["public_visibility"]["reason"] = scan_and_redact_text(
            clean_journey["public_visibility"]["reason"],
            f"journeys.{jid}.public_visibility.reason",
            redactions,
        )

        # Sanitize evidence references and drop any unsafe inspected URL entries.
        clean_evidence: list[dict[str, Any]] = []
        for idx, ev in enumerate(clean_journey["source_evidence"]):
            ev_copy = deepcopy(ev)
            if ev_copy.get("source_file") == "inspected_url":
                canon_ref, reason = normalize_public_url(
                    ev_copy.get("ref"), allow_tel=False, allow_fragment=True
                )
                if canon_ref is None:
                    redactions.append({
                        "source_field": f"journeys.{jid}.source_evidence[{idx}].ref",
                        "rule": reason,
                        "action": "dropped_unsafe_url",
                    })
                    continue
                ev_copy["ref"] = canon_ref
            else:
                # Raw evidence stays in the internal profile. The public projection names
                # the source record by ID and digest only, never its free text or locations.
                ev_copy["ref"], ev_copy["summary"] = _public_evidence_ref_and_summary(ev_copy)
            ev_copy["ref"] = scan_and_redact_text(
                ev_copy["ref"], f"journeys.{jid}.source_evidence[{idx}].ref", redactions
            )
            ev_copy["summary"] = scan_and_redact_text(
                ev_copy["summary"], f"journeys.{jid}.source_evidence[{idx}].summary", redactions
            )
            clean_evidence.append(ev_copy)

        if not clean_evidence:
            journey_traces.append({
                "journey_id": jid,
                "source_evidence_ids": [],
                "internal_status": journey["status"],
                "internal_verification_level": journey["verification_level"],
                "approved_for_public_disclosure": True,
                "decision": "excluded",
                "exclusion_reasons": ["missing_source_evidence"],
                "interface_traces": [
                    {k: v for k, v in row.items() if k != "url"} for row in interface_traces
                ],
            })
            continue

        clean_journey["source_evidence"] = clean_evidence
        public_journeys.append(clean_journey)
        journey_traces.append({
            "journey_id": jid,
            "source_evidence_ids": [ev["evidence_id"] for ev in clean_evidence],
            "internal_status": journey["status"],
            "internal_verification_level": journey["verification_level"],
            "approved_for_public_disclosure": True,
            "decision": "exported",
            "exclusion_reasons": [],
            "interface_traces": interface_traces,
        })

    public_profile = {
        "schema_version": SCHEMA_VERSION,
        "artifact_kind": "public_capability_profile",
        "artifact_sensitivity": PUBLIC_SENSITIVITY,
        "artifact_guarantee": ARTIFACT_GUARANTEE,
        "merchant": merchant,
        "source_inputs": profile_copy["source_inputs"],
        "journeys": public_journeys,
    }

    public_errors = validate_capability_profile(
        public_profile, public=True, verification_result=verification_result
    )
    if public_errors:
        raise ValueError("public capability profile failed fail-closed validation: " + "; ".join(public_errors))

    instructions_md = render_agent_instructions(public_profile)
    instr_errors: list[str] = []
    _scan_object_strings(instructions_md, "agent-instructions.md", instr_errors, check_emails=True, check_urls=True)
    if instr_errors:
        raise ValueError("agent-instructions.md failed privacy validation: " + "; ".join(instr_errors))

    poppy_adapter = adapter or PoppyAdapter()
    poppy_result: AdapterResult = poppy_adapter.export(
        public_profile, desk_poppy=desk_poppy, desk_discovery=desk_discovery
    )

    resolved_desk_sha = desk_poppy_sha256
    if resolved_desk_sha is None and desk_poppy is not None:
        resolved_desk_sha = sha256_json(desk_poppy)

    candidate_iface_total = (
        int(build_audit["candidate_interface_count"])
        if build_audit and "candidate_interface_count" in build_audit
        else sum(len(j.get("interfaces") or []) for j in (internal_profile.get("journeys") or []))
    )

    export_trace = {
        "trace_version": SCHEMA_VERSION,
        "merchant_origin": merchant["origin"],
        "source_inputs": profile_copy["source_inputs"],
        "profile_digest": sha256_json(internal_profile),
        "public_profile_digest": sha256_json(public_profile),
        "before_summary": {
            "candidate_journey_count": len(internal_profile.get("journeys") or []),
            "candidate_interface_count": candidate_iface_total,
        },
        "after_summary": {
            "exported_journey_count": len(public_journeys),
            "excluded_journey_count": sum(1 for row in journey_traces if row["decision"] == "excluded"),
            "rejected_interface_count": rejected_interface_count,
            "redaction_count": len(redactions),
            "poppy_status": poppy_result.status,
        },
        "journey_traces": journey_traces,
        "redactions": redactions,
        "poppy_adapter": {
            "adapter_name": poppy_result.adapter_name,
            "protocol_version": poppy_result.protocol_version,
            "draft_generated": poppy_result.document is not None,
            "output_file": poppy_result.output_filename if poppy_result.document is not None else None,
            "desk_poppy_sha256": resolved_desk_sha,
            "auto_published": poppy_result.auto_published,
            "status": poppy_result.status,
            "reconciliation": poppy_result.reconciliation,
            "field_mappings": poppy_result.field_mappings,
            "omitted_claims": poppy_result.omitted_claims,
            "refusal_reasons": poppy_result.refusal_reasons,
        },
    }

    # Final fail-closed privacy/URL/secret validation across the ENTIRE export trace.
    trace_errors: list[str] = []
    _scan_object_strings(export_trace, "export-trace.json", trace_errors, check_emails=True, check_urls=True)
    if trace_errors:
        raise ValueError("export-trace.json failed privacy validation: " + "; ".join(trace_errors))

    return {
        "public_profile": public_profile,
        "agent_instructions_md": instructions_md,
        "poppy_result": poppy_result,
        "export_trace": export_trace,
    }


def write_export_bundle(out_dir: Path, bundle: dict[str, Any]) -> dict[str, Path | None]:
    """Write exported artifacts deterministically to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    public_path = out_dir / "merchant-capability-profile.public.json"
    instructions_path = out_dir / "agent-instructions.md"
    trace_path = out_dir / "export-trace.json"
    poppy_path = out_dir / "poppy.draft.json"

    atomic_write_text(public_path, canonical_json(bundle["public_profile"]))
    atomic_write_text(instructions_path, bundle["agent_instructions_md"])
    atomic_write_text(trace_path, canonical_json(bundle["export_trace"]))

    poppy_result: AdapterResult = bundle["poppy_result"]
    if poppy_result.document is not None:
        atomic_write_text(poppy_path, canonical_json(poppy_result.document))
        written_poppy: Path | None = poppy_path
    else:
        poppy_path.unlink(missing_ok=True)
        written_poppy = None

    return {
        "public_profile": public_path,
        "agent_instructions": instructions_path,
        "poppy_draft": written_poppy,
        "export_trace": trace_path,
    }


def _check_bound_independent_completion(
    profile_data: dict[str, Any],
    jid: str,
    verification_result: dict[str, Any] | None,
) -> str | None:
    """Return error message if independently_completed lacks a valid bound external proof."""
    if verification_result is None:
        return "'independently_completed' requires a validated external verification_result bound to this profile"
    vr_errors = validate_verification_result(verification_result)
    if vr_errors:
        return "attached verification_result is invalid: " + "; ".join(vr_errors)
    if verification_result.get("evaluator", {}).get("mode") != "independent_runtime_eval":
        return "'independently_completed' requires evaluator.mode='independent_runtime_eval'"
    expected_digest = sha256_json(profile_data)
    if verification_result.get("capability_profile_digest") != expected_digest:
        return "attached verification_result capability_profile_digest does not match this profile"
    merchant_origin = (profile_data.get("merchant") or {}).get("origin")
    if not merchant_origin or verification_result.get("merchant_origin") != merchant_origin:
        return "attached verification_result merchant_origin does not match this profile"
    row = next(
        (r for r in (verification_result.get("results") or []) if isinstance(r, dict) and r.get("journey_id") == jid),
        None,
    )
    if row is None:
        return f"attached verification_result has no result entry for journey {jid!r}"
    if row.get("authoritative_outcome") != "independently_completed":
        return f"attached verification_result authoritative_outcome for {jid!r} is not 'independently_completed'"
    step = row.get("actual_named_assistant_step") or {}
    counts = step.get("raw_counts") or {}
    readback = row.get("authoritative_readback") or {}
    if step.get("observation_status") != "observed" or (counts.get("completed") or 0) < 1:
        return f"attached verification_result lacks observed completed run for {jid!r}"
    if (
        readback.get("verified") is not True
        or not _nonempty_str(readback.get("system_of_record"))
        or not _nonempty_str(readback.get("evidence_ref"))
    ):
        return f"attached verification_result lacks attributable authoritative_readback for {jid!r}"
    return None


def validate_capability_profile(
    data: Any,
    *,
    public: bool = False,
    verification_result: dict[str, Any] | None = None,
) -> list[str]:
    """Validate an internal or public capability profile against full nested schema + fail-closed rules."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["/: expected JSON object"]
    errors.extend(schema_errors(data, load_schema("capability-profile.schema.json")))

    expected_top = {
        "schema_version", "artifact_kind", "artifact_sensitivity", "artifact_guarantee",
        "merchant", "source_inputs", "journeys",
    }
    for key in sorted(set(data) - expected_top):
        errors.append(f"/{key}: unexpected field")
    for key in sorted(expected_top - set(data)):
        errors.append(f"/{key}: required")

    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"/schema_version: expected {SCHEMA_VERSION!r}")
    artifact_kind = data.get("artifact_kind")
    if artifact_kind not in ARTIFACT_KINDS:
        errors.append(f"/artifact_kind: expected one of {ARTIFACT_KINDS}")
    if public and artifact_kind != "public_capability_profile":
        errors.append("/artifact_kind: public validation requires 'public_capability_profile'")
    sensitivity = data.get("artifact_sensitivity")
    if sensitivity not in ARTIFACT_SENSITIVITIES:
        errors.append(f"/artifact_sensitivity: expected one of {ARTIFACT_SENSITIVITIES}")
    elif artifact_kind == "internal_capability_profile" and sensitivity != INTERNAL_SENSITIVITY:
        errors.append(f"/artifact_sensitivity: internal profile requires {INTERNAL_SENSITIVITY!r}")
    elif artifact_kind == "public_capability_profile" and sensitivity != PUBLIC_SENSITIVITY:
        errors.append(f"/artifact_sensitivity: public profile requires {PUBLIC_SENSITIVITY!r}")
    if data.get("artifact_guarantee") != ARTIFACT_GUARANTEE:
        errors.append(f"/artifact_guarantee: expected {ARTIFACT_GUARANTEE!r}")

    merchant = data.get("merchant")
    if not isinstance(merchant, dict):
        errors.append("/merchant: expected object")
    else:
        allowed_merchant = {"name", "origin", "source_mode", "read_at", "contact", "desk_discovery"}
        required_merchant = {"name", "origin", "source_mode", "read_at"}
        for key in sorted(set(merchant) - allowed_merchant):
            errors.append(f"/merchant/{key}: unexpected field")
        for key in sorted(required_merchant - set(merchant)):
            errors.append(f"/merchant/{key}: required")
        for key in ("name", "read_at"):
            if not _nonempty_str(merchant.get(key)):
                errors.append(f"/merchant/{key}: expected non-empty string")
        if merchant.get("source_mode") not in ("code", "docs"):
            errors.append("/merchant/source_mode: expected 'code' or 'docs'")

        origin_val = merchant.get("origin")
        if origin_val is not None:
            norm_o, _, origin_err = normalize_public_origin(origin_val)
            if origin_err or norm_o != origin_val:
                errors.append(f"/merchant/origin: {origin_err or 'must be canonical lowercase https:// origin'}")

        if "contact" in merchant:
            contact = merchant["contact"]
            if not isinstance(contact, dict):
                errors.append("/merchant/contact: expected object")
            else:
                for key in sorted(set(contact) - {"phone", "url", "hours"}):
                    errors.append(f"/merchant/contact/{key}: unexpected field")
                for key in ("phone", "hours"):
                    if key in contact and not _nonempty_str(contact[key]):
                        errors.append(f"/merchant/contact/{key}: expected non-empty string")
                if "url" in contact:
                    ok, reason = validate_public_url(contact["url"], allow_tel=False, allow_fragment=False)
                    if not ok:
                        errors.append(f"/merchant/contact/url: {reason}")

        if "desk_discovery" in merchant:
            if public or artifact_kind == "public_capability_profile":
                errors.append("/merchant/desk_discovery: internal desk discovery metadata is forbidden in public profile")
            dd = merchant["desk_discovery"]
            if not isinstance(dd, dict):
                errors.append("/merchant/desk_discovery: expected object")
            else:
                allowed_dd = {"has_act_desk", "desk_origin", "desk_mcp_url", "bridge_present", "bridge_open_blocking"}
                req_dd = {"has_act_desk", "bridge_present", "bridge_open_blocking"}
                for key in sorted(set(dd) - allowed_dd):
                    errors.append(f"/merchant/desk_discovery/{key}: unexpected field")
                for key in sorted(req_dd - set(dd)):
                    errors.append(f"/merchant/desk_discovery/{key}: required")
                if type(dd.get("has_act_desk")) is not bool:
                    errors.append("/merchant/desk_discovery/has_act_desk: expected boolean")
                if type(dd.get("bridge_present")) is not bool:
                    errors.append("/merchant/desk_discovery/bridge_present: expected boolean")
                bob = dd.get("bridge_open_blocking")
                if not isinstance(bob, list) or not all(_nonempty_str(item) for item in bob):
                    errors.append("/merchant/desk_discovery/bridge_open_blocking: expected array of non-empty strings")
                if dd.get("desk_origin") is not None:
                    _, _, err = normalize_public_origin(dd["desk_origin"])
                    if err:
                        errors.append(f"/merchant/desk_discovery/desk_origin: {err}")
                if dd.get("desk_mcp_url") is not None:
                    ok, reason = validate_public_url(dd["desk_mcp_url"], allow_tel=False, allow_fragment=False)
                    if not ok:
                        errors.append(f"/merchant/desk_discovery/desk_mcp_url: {reason}")

    source_inputs = data.get("source_inputs")
    if not isinstance(source_inputs, dict):
        errors.append("/source_inputs: expected object")
    else:
        for key, row in source_inputs.items():
            if not isinstance(row, dict) or set(row) != {"present", "sha256"}:
                errors.append(f"/source_inputs/{key}: expected {{present, sha256}}")
                continue
            if type(row["present"]) is not bool:
                errors.append(f"/source_inputs/{key}/present: expected boolean")
            digest = row["sha256"]
            if row["present"]:
                if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
                    errors.append(f"/source_inputs/{key}/sha256: expected sha256:<64 hex>")
            elif digest is not None:
                errors.append(f"/source_inputs/{key}/sha256: expected null when absent")

    journeys = data.get("journeys")
    if not isinstance(journeys, list):
        errors.append("/journeys: expected array")
        return errors

    seen_ids: set[str] = set()
    for idx, journey in enumerate(journeys):
        at = f"/journeys/{idx}"
        if not isinstance(journey, dict):
            errors.append(f"{at}: expected object")
            continue
        req_keys = {
            "journey_id", "title", "status", "interfaces", "requirements",
            "source_evidence", "verification_level", "public_visibility",
        }
        for key in sorted(set(journey) - req_keys):
            errors.append(f"{at}/{key}: unexpected field")
        for key in sorted(req_keys - set(journey)):
            errors.append(f"{at}/{key}: required")

        jid = journey.get("journey_id")
        if not isinstance(jid, str) or not JOURNEY_ID_RE.fullmatch(jid):
            errors.append(f"{at}/journey_id: invalid journey_id")
        elif jid in seen_ids:
            errors.append(f"{at}/journey_id: duplicate journey_id {jid!r}")
        else:
            seen_ids.add(jid)

        if not _nonempty_str(journey.get("title")):
            errors.append(f"{at}/title: expected non-empty string")
        status = journey.get("status")
        if status not in JOURNEY_STATUSES:
            errors.append(f"{at}/status: invalid status")
        vlevel = journey.get("verification_level")
        if vlevel not in VERIFICATION_LEVELS:
            errors.append(f"{at}/verification_level: invalid verification_level")
        elif vlevel == "independently_completed":
            bound_err = _check_bound_independent_completion(data, str(jid or ""), verification_result)
            if bound_err:
                errors.append(f"{at}/verification_level: {bound_err}")

        interfaces = journey.get("interfaces")
        if not isinstance(interfaces, list):
            errors.append(f"{at}/interfaces: expected array")
        else:
            if public and status == "supported" and not interfaces:
                errors.append(f"{at}/interfaces: supported public journey must have at least one valid interface")
            expected_iface_keys = {"kind", "url", "description", "auth_active", "auth_mechanism", "source_action_ids"}
            for i_idx, iface in enumerate(interfaces):
                iat = f"{at}/interfaces/{i_idx}"
                if not isinstance(iface, dict):
                    errors.append(f"{iat}: expected object")
                    continue
                for key in sorted(set(iface) - expected_iface_keys):
                    errors.append(f"{iat}/{key}: unexpected field")
                for key in sorted(expected_iface_keys - set(iface)):
                    errors.append(f"{iat}/{key}: required")
                if iface.get("kind") not in INTERFACE_KINDS:
                    errors.append(f"{iat}/kind: invalid interface kind")
                if not _nonempty_str(iface.get("description")):
                    errors.append(f"{iat}/description: expected non-empty string")
                if type(iface.get("auth_active")) is not bool:
                    errors.append(f"{iat}/auth_active: expected boolean")
                if iface.get("auth_mechanism") not in AUTH_MECHANISMS:
                    errors.append(f"{iat}/auth_mechanism: invalid auth_mechanism")
                sids = iface.get("source_action_ids")
                if not isinstance(sids, list) or not all(_nonempty_str(s) for s in sids):
                    errors.append(f"{iat}/source_action_ids: expected array of non-empty strings")
                url = iface.get("url")
                allow_tel = iface.get("kind") == "staff_handoff"
                if url is None:
                    if public and not allow_tel:
                        errors.append(f"{iat}/url: non-staff public interface requires a valid https:// URL")
                else:
                    ok, reason = validate_public_url(url, allow_tel=allow_tel, allow_fragment=False)
                    if not ok:
                        errors.append(f"{iat}/url: {reason}")

        req = journey.get("requirements")
        if not isinstance(req, dict):
            errors.append(f"{at}/requirements: expected object")
        else:
            expected_req = {"inputs", "material_terms", "identity", "consent_write_approval", "staff_fallback"}
            for key in sorted(set(req) - expected_req):
                errors.append(f"{at}/requirements/{key}: unexpected field")
            for key in sorted(expected_req - set(req)):
                errors.append(f"{at}/requirements/{key}: required")
            inputs_val = req.get("inputs")
            if not isinstance(inputs_val, list) or not all(_nonempty_str(item) for item in inputs_val):
                errors.append(f"{at}/requirements/inputs: expected array of non-empty strings")
            terms = req.get("material_terms")
            if not isinstance(terms, dict) or set(terms) != set(MATERIAL_TERM_KEYS):
                errors.append(f"{at}/requirements/material_terms: must contain exact keys {MATERIAL_TERM_KEYS}")
            else:
                for tkey in MATERIAL_TERM_KEYS:
                    if not _nonempty_str(terms.get(tkey)):
                        errors.append(f"{at}/requirements/material_terms/{tkey}: expected non-empty string")
            ident = req.get("identity")
            if not isinstance(ident, dict):
                errors.append(f"{at}/requirements/identity: expected object")
            else:
                for key in sorted(set(ident) - {"required", "kind", "details"}):
                    errors.append(f"{at}/requirements/identity/{key}: unexpected field")
                if (
                    ident.get("kind") not in IDENTITY_KINDS
                    or type(ident.get("required")) is not bool
                    or not _nonempty_str(ident.get("details"))
                ):
                    errors.append(f"{at}/requirements/identity: invalid identity object")
            consent = req.get("consent_write_approval")
            if not isinstance(consent, dict):
                errors.append(f"{at}/requirements/consent_write_approval: expected object")
            else:
                for key in sorted(set(consent) - {"required", "mechanism", "notes"}):
                    errors.append(f"{at}/requirements/consent_write_approval/{key}: unexpected field")
                if (
                    consent.get("mechanism") not in CONSENT_MECHANISMS
                    or type(consent.get("required")) is not bool
                    or not _nonempty_str(consent.get("notes"))
                ):
                    errors.append(f"{at}/requirements/consent_write_approval: invalid consent object")
            fb = req.get("staff_fallback")
            if not isinstance(fb, dict):
                errors.append(f"{at}/requirements/staff_fallback: expected object")
            else:
                for key in sorted(set(fb) - {"available", "channel", "target", "notes"}):
                    errors.append(f"{at}/requirements/staff_fallback/{key}: unexpected field")
                if (
                    type(fb.get("available")) is not bool
                    or not _nonempty_str(fb.get("channel"))
                    or not _nonempty_str(fb.get("notes"))
                    or (fb.get("target") is not None and not _nonempty_str(fb.get("target")))
                ):
                    errors.append(f"{at}/requirements/staff_fallback: invalid staff_fallback object")
                elif fb.get("target") is not None:
                    ok, reason = validate_public_url(fb["target"], allow_tel=True, allow_fragment=False)
                    if not ok:
                        errors.append(f"{at}/requirements/staff_fallback/target: {reason}")

        evidence = journey.get("source_evidence")
        if not isinstance(evidence, list):
            errors.append(f"{at}/source_evidence: expected array")
        else:
            if public and not evidence:
                errors.append(f"{at}/source_evidence: public journey requires at least one source_evidence entry")
            expected_ev = {"evidence_id", "source_file", "ref", "source_digest", "summary"}
            for e_idx, ev in enumerate(evidence):
                eat = f"{at}/source_evidence/{e_idx}"
                if not isinstance(ev, dict):
                    errors.append(f"{eat}: expected object")
                    continue
                for key in sorted(set(ev) - expected_ev):
                    errors.append(f"{eat}/{key}: unexpected field")
                for key in sorted(expected_ev - set(ev)):
                    errors.append(f"{eat}/{key}: required")
                if ev.get("source_file") not in EVIDENCE_SOURCES:
                    errors.append(f"{eat}/source_file: invalid source_file")
                if not _nonempty_str(ev.get("evidence_id")) or not _nonempty_str(ev.get("ref")):
                    errors.append(f"{eat}: evidence_id and ref required")
                if ev.get("source_file") == "inspected_url":
                    ok, reason = validate_public_url(ev.get("ref"), allow_tel=False, allow_fragment=True)
                    if not ok:
                        errors.append(f"{eat}/ref: {reason}")
                if not isinstance(ev.get("source_digest"), str) or not SHA256_RE.fullmatch(ev["source_digest"]):
                    errors.append(f"{eat}/source_digest: expected sha256:<64 hex>")
                if not _nonempty_str(ev.get("summary")):
                    errors.append(f"{eat}/summary: expected non-empty string")

        vis = journey.get("public_visibility")
        if not isinstance(vis, dict):
            errors.append(f"{at}/public_visibility: expected object")
        else:
            expected_vis = {"approved_for_public_disclosure", "approved_by", "approved_at", "reason"}
            for key in sorted(set(vis) - expected_vis):
                errors.append(f"{at}/public_visibility/{key}: unexpected field")
            for key in sorted(expected_vis - set(vis)):
                errors.append(f"{at}/public_visibility/{key}: required")
            approved = vis.get("approved_for_public_disclosure")
            if type(approved) is not bool:
                errors.append(f"{at}/public_visibility/approved_for_public_disclosure: expected boolean")
            if public and approved is not True:
                errors.append(f"{at}/public_visibility/approved_for_public_disclosure: must be true for public profile")
            if approved is True:
                if not _nonempty_str(vis.get("approved_by")):
                    errors.append(f"{at}/public_visibility/approved_by: required when approved")
                if not _is_iso_datetime(vis.get("approved_at")):
                    errors.append(f"{at}/public_visibility/approved_at: valid ISO-8601 UTC timestamp required")
            if not _nonempty_str(vis.get("reason")):
                errors.append(f"{at}/public_visibility/reason: expected non-empty string")

    # Enforce secret + unsafe embedded URL checks on BOTH internal portable and public profiles.
    _scan_object_strings(data, "", errors, check_emails=public, check_urls=True)
    return errors


def validate_verification_result(data: Any) -> list[str]:
    """Validate an attachable runtime verification-result.json offline."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["/: expected JSON object"]
    errors.extend(schema_errors(data, load_schema("verification-result.schema.json")))

    req_top = {
        "schema_version", "contract_note", "merchant_origin",
        "capability_profile_digest", "recorded_at", "evaluator", "results",
    }
    for key in sorted(set(data) - req_top):
        errors.append(f"/{key}: unexpected field")
    for key in sorted(req_top - set(data)):
        errors.append(f"/{key}: required")

    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"/schema_version: expected {SCHEMA_VERSION!r}")
    if not _nonempty_str(data.get("contract_note")):
        errors.append("/contract_note: expected non-empty string")
    _, _, origin_err = normalize_public_origin(data.get("merchant_origin", ""))
    if origin_err:
        errors.append(f"/merchant_origin: {origin_err}")
    digest = data.get("capability_profile_digest")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        errors.append("/capability_profile_digest: expected sha256:<64 hex>")
    if not _is_iso_datetime(data.get("recorded_at")):
        errors.append("/recorded_at: expected ISO-8601 timestamp with timezone")

    evaluator = data.get("evaluator")
    if not isinstance(evaluator, dict) or set(evaluator) != {"tool", "mode", "notes"}:
        errors.append("/evaluator: expected {tool, mode, notes}")
    else:
        if not _nonempty_str(evaluator.get("tool")):
            errors.append("/evaluator/tool: expected non-empty string")
        if evaluator.get("mode") not in EVALUATOR_MODES:
            errors.append(f"/evaluator/mode: expected one of {EVALUATOR_MODES}")
        if not _nonempty_str(evaluator.get("notes")):
            errors.append("/evaluator/notes: expected non-empty string")

    results = data.get("results")
    if not isinstance(results, list) or not results:
        errors.append("/results: expected non-empty array")
        return errors

    seen_journeys: set[str] = set()
    for idx, row in enumerate(results):
        at = f"/results/{idx}"
        if not isinstance(row, dict):
            errors.append(f"{at}: expected object")
            continue
        allowed = {
            "journey_id", "declared", "actual_named_assistant_step",
            "authoritative_outcome", "authoritative_readback", "notes",
        }
        required = allowed - {"notes"}
        for key in sorted(set(row) - allowed):
            errors.append(f"{at}/{key}: unexpected field")
        for key in sorted(required - set(row)):
            errors.append(f"{at}/{key}: required")

        jid = row.get("journey_id")
        if not isinstance(jid, str) or not JOURNEY_ID_RE.fullmatch(jid):
            errors.append(f"{at}/journey_id: invalid journey_id")
        elif jid in seen_journeys:
            errors.append(f"{at}/journey_id: duplicate journey_id {jid!r}")
        else:
            seen_journeys.add(jid)

        declared = row.get("declared")
        if not isinstance(declared, dict) or set(declared) != {
            "status", "verification_level", "interface_kinds", "publicly_approved",
        }:
            errors.append(f"{at}/declared: expected {{status, verification_level, interface_kinds, publicly_approved}}")
        else:
            if declared.get("status") not in JOURNEY_STATUSES:
                errors.append(f"{at}/declared/status: invalid status")
            if declared.get("verification_level") not in VERIFICATION_LEVELS:
                errors.append(f"{at}/declared/verification_level: invalid verification_level")
            if type(declared.get("publicly_approved")) is not bool:
                errors.append(f"{at}/declared/publicly_approved: expected boolean")
            ikinds = declared.get("interface_kinds")
            if not isinstance(ikinds, list) or not all(k in INTERFACE_KINDS for k in ikinds):
                errors.append(f"{at}/declared/interface_kinds: expected array of valid interface kinds")

        step = row.get("actual_named_assistant_step")
        obs_status = None
        counts = None
        if not isinstance(step, dict) or set(step) != {
            "assistant_name", "observation_date", "observation_status",
            "step_reached", "stopped_reason", "raw_counts",
        }:
            errors.append(f"{at}/actual_named_assistant_step: invalid object shape")
        else:
            if not _nonempty_str(step.get("assistant_name")):
                errors.append(f"{at}/actual_named_assistant_step/assistant_name: expected non-empty string")
            obs_date = step.get("observation_date")
            if obs_date is not None and (not isinstance(obs_date, str) or not DATE_RE.fullmatch(obs_date)):
                errors.append(f"{at}/actual_named_assistant_step/observation_date: expected YYYY-MM-DD or null")
            obs_status = step.get("observation_status")
            if obs_status not in OBSERVATION_STATUSES:
                errors.append(f"{at}/actual_named_assistant_step/observation_status: invalid observation_status")
            if obs_status == "observed" and obs_date is None:
                errors.append(f"{at}/actual_named_assistant_step/observation_date: required when observed")
            if not _nonempty_str(step.get("step_reached")):
                errors.append(f"{at}/actual_named_assistant_step/step_reached: expected non-empty string")
            counts = step.get("raw_counts")
            expected_counts = {
                "attempts", "completed", "reached_final_confirmation",
                "blocked", "wrong_terms", "permission_prompts",
            }
            if not isinstance(counts, dict) or set(counts) != expected_counts:
                errors.append(f"{at}/actual_named_assistant_step/raw_counts: invalid count keys")
            else:
                for ckey in ("attempts", "completed", "reached_final_confirmation", "blocked", "wrong_terms"):
                    val = counts.get(ckey)
                    if type(val) is not int or val < 0:
                        errors.append(f"{at}/actual_named_assistant_step/raw_counts/{ckey}: expected integer >= 0")
                pp = counts.get("permission_prompts")
                if pp is not None and (type(pp) is not int or pp < 0):
                    errors.append(f"{at}/actual_named_assistant_step/raw_counts/permission_prompts: expected integer >= 0 or null")
                if all(type(counts.get(k)) is int for k in ("attempts", "completed", "reached_final_confirmation", "blocked", "wrong_terms")):
                    attempts = counts["attempts"]
                    for ckey in ("completed", "reached_final_confirmation", "blocked", "wrong_terms"):
                        if counts[ckey] > attempts:
                            errors.append(f"{at}/actual_named_assistant_step/raw_counts/{ckey}: cannot exceed attempts")
                    if obs_status == "not_observed" and attempts != 0:
                        errors.append(f"{at}/actual_named_assistant_step/raw_counts/attempts: must be 0 when not_observed")

        outcome = row.get("authoritative_outcome")
        if outcome not in AUTHORITATIVE_OUTCOMES:
            errors.append(f"{at}/authoritative_outcome: invalid authoritative_outcome")

        readback = row.get("authoritative_readback")
        if not isinstance(readback, dict) or set(readback) != {"verified", "system_of_record", "evidence_ref"}:
            errors.append(f"{at}/authoritative_readback: expected {{verified, system_of_record, evidence_ref}}")
        else:
            if type(readback.get("verified")) is not bool:
                errors.append(f"{at}/authoritative_readback/verified: expected boolean")

            completed_positive = isinstance(counts, dict) and type(counts.get("completed")) is int and counts["completed"] > 0
            if readback.get("verified") is True or completed_positive:
                if not _nonempty_str(readback.get("system_of_record")):
                    errors.append(
                        f"{at}/authoritative_readback/system_of_record: non-empty string required when completed > 0 or verified=true"
                    )
                if not _nonempty_str(readback.get("evidence_ref")):
                    errors.append(
                        f"{at}/authoritative_readback/evidence_ref: non-empty string required when completed > 0 or verified=true"
                    )

        # Strict separation: independently_completed requires observed run + >=1 completed + verified readback.
        if outcome == "independently_completed":
            if obs_status != "observed":
                errors.append(f"{at}/authoritative_outcome: independently_completed requires observation_status='observed'")
            if not isinstance(counts, dict) or type(counts.get("completed")) is not int or counts["completed"] < 1:
                errors.append(f"{at}/authoritative_outcome: independently_completed requires raw_counts.completed >= 1")
            if not isinstance(readback, dict) or readback.get("verified") is not True:
                errors.append(f"{at}/authoritative_outcome: independently_completed requires authoritative_readback.verified=true")

        if obs_status == "not_observed" and outcome in ("independently_completed", "reaches_final_confirmation_only"):
            errors.append(f"{at}/authoritative_outcome: not_observed cannot claim {outcome!r}")

    _scan_object_strings(data, "", errors, check_emails=True, check_urls=True)
    return errors
