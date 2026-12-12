"""Verified merchant capability profile builder, validator, redactor, and exporter.

Pure Python standard library implementation extending Component 1 (Survey and
Office Hours) without inventing a second interview or rebuilding ACT's desk.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import ipaddress
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlsplit

from adapters import AdapterResult
from adapters.poppy import (
    CREDENTIAL_QUERY_KEYS,
    PRIVATE_HOST_SUFFIXES,
    PRIVATE_PATH_SEGMENTS,
    PoppyAdapter,
    normalize_public_origin,
)

SCHEMA_VERSION = "1.0"
ARTIFACT_GUARANTEE = "spec_valid_declaration_only_not_runtime_proof"
ARTIFACT_KINDS = ("internal_capability_profile", "public_capability_profile")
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
TEL_RE = re.compile(r"^tel:\+?[0-9][0-9\-() ]{5,24}$")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
SAFE_EMAIL_DOMAINS = frozenset({"example.com", "example.test"})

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
    (
        "credential_assignment",
        re.compile(
            r"\b(?:api_key|apikey|access_token|auth_token|client_secret|secret_key|password|token)"
            r"\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{6,}['\"]?",
            re.IGNORECASE,
        ),
    ),
)


def canonical_json(data: Any) -> str:
    """Serialize deterministically with sorted keys and stable formatting."""
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"


def sha256_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def sha256_json(data: Any) -> str:
    return sha256_bytes(canonical_json(data).encode("utf-8"))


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


def _is_iso_datetime(value: Any) -> bool:
    if not _nonempty_str(value):
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.utcoffset() is not None


def _is_private_or_local_host(host: str) -> bool:
    lowered = host.rstrip(".").lower()
    if lowered in ("localhost", "0.0.0.0", "::", "::1"):
        return True
    if any(lowered.endswith(suffix) for suffix in PRIVATE_HOST_SUFFIXES):
        return True
    try:
        addr = ipaddress.ip_address(lowered)
    except ValueError:
        return "." not in lowered
    return (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_public_url(url: Any, *, allow_tel: bool = False) -> tuple[bool, str]:
    """Validate that a public interface URL is safe for external publication."""
    if not _nonempty_str(url) or re.search(r"\s", url):
        return False, "invalid_or_blank_url"
    if allow_tel and url.startswith("tel:"):
        return (True, "validated_tel_target") if TEL_RE.fullmatch(url) else (False, "invalid_tel_target")
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        return False, "rejected_non_https_url"
    if parts.username or parts.password:
        return False, "rejected_url_userinfo"
    host = (parts.hostname or "").lower()
    if not host or _is_private_or_local_host(host):
        return False, "rejected_private_or_local_host"
    try:
        _ = parts.port
    except ValueError:
        return False, "rejected_invalid_port"
    segments = [seg.lower() for seg in parts.path.split("/") if seg]
    if any(seg in PRIVATE_PATH_SEGMENTS for seg in segments):
        return False, "rejected_private_or_admin_path"
    if parts.query:
        for pair in parts.query.split("&"):
            key = pair.split("=", 1)[0].strip().lower()
            if key in CREDENTIAL_QUERY_KEYS:
                return False, "rejected_credential_query_param"
    if find_text_secrets(url):
        return False, "rejected_secret_in_url"
    return True, "validated_public_https_url"


def redact_url_for_trace(url: Any) -> str:
    """Return a safe, redacted representation of a rejected URL for audit traces."""
    if not isinstance(url, str) or not url.strip():
        return "[REDACTED_EMPTY_URL]"
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or _is_private_or_local_host(host) or parts.scheme.lower() != "https":
        return "[REDACTED_PRIVATE_OR_NON_HTTPS_URL]"
    return f"https://{host}/[REDACTED_REJECTED_PATH]"


def find_text_secrets(text: str) -> list[str]:
    """Return secret rule names matched inside text."""
    if not isinstance(text, str):
        return []
    matched: list[str] = []
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            matched.append(name)
    return matched


def find_disallowed_emails(text: str) -> list[str]:
    if not isinstance(text, str):
        return []
    found: list[str] = []
    for match in EMAIL_RE.finditer(text):
        domain = match.group(1).lower()
        if domain not in SAFE_EMAIL_DOMAINS:
            found.append(match.group(0))
    return found


def scan_and_redact_text(
    text: str,
    field_path: str,
    redactions: list[dict[str, str]],
) -> str:
    """Strip secrets/tokens and unapproved emails before public export."""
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
    return result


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
    if requested_status in JOURNEY_STATUSES:
        if requested_status == "supported" and not matched_actions and not interfaces:
            return "unknown"
        return requested_status
    if not matched_actions:
        return "unknown"
    marks = {row.get("mark") for row in matched_marks}
    if marks == {"not_offered"}:
        return "unsupported"
    if all(action.get("reached_today") == "staff only" for action in matched_actions):
        return "intentional_human_handoff"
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
) -> str:
    # Component 1 alone NEVER grants independently_completed.
    if requested_level == "independently_completed":
        downgrade_notes.append(
            "verification_level_capped: Component 1 cannot grant independently_completed without "
            "an attached authoritative runtime verification result."
        )
        requested_level = "observed"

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
    return "observed" if has_observed_evidence else "declared"


def _build_requirements(
    spec: dict[str, Any],
    matched_actions: list[dict[str, Any]],
    referenced_decisions: list[dict[str, Any]],
    merchant_contact: dict[str, Any],
    status: str,
) -> dict[str, Any]:
    raw_terms = spec.get("material_terms") if isinstance(spec.get("material_terms"), dict) else {}
    material_terms = {
        key: str(raw_terms[key]).strip() if _nonempty_str(raw_terms.get(key)) else "unknown"
        for key in MATERIAL_TERM_KEYS
    }

    inputs = [str(item).strip() for item in (spec.get("inputs") or []) if _nonempty_str(item)]

    raw_identity = spec.get("identity") if isinstance(spec.get("identity"), dict) else {}
    if raw_identity:
        identity = {
            "required": bool(raw_identity.get("required", False)),
            "kind": raw_identity.get("kind") if raw_identity.get("kind") in IDENTITY_KINDS else "none",
            "details": str(raw_identity.get("details") or "See merchant requirements.").strip(),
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
        consent = {
            "required": bool(raw_consent.get("required", True)),
            "mechanism": (
                raw_consent.get("mechanism")
                if raw_consent.get("mechanism") in CONSENT_MECHANISMS
                else "unknown"
            ),
            "notes": str(raw_consent.get("notes") or "Confirm exact terms before committing.").strip(),
        }
    else:
        writes = any(bool(a.get("changes")) or a.get("money") != "none" for a in matched_actions)
        if status == "intentional_human_handoff":
            mechanism = "staff_confirmation"
            notes = "Handled directly by staff; assistant hands off without writing."
        elif status in ("unsupported", "unknown"):
            mechanism = "unknown"
            notes = "Write approval path is unconfirmed or unavailable."
        elif writes:
            mechanism = "explicit_human_approval"
            notes = "Requires explicit human confirmation of exact material terms before committing."
        else:
            mechanism = "none_read_only"
            notes = "Read-only lookup with no state change."
        consent = {"required": writes or status == "intentional_human_handoff", "mechanism": mechanism, "notes": notes}

    raw_fallback = spec.get("staff_fallback") if isinstance(spec.get("staff_fallback"), dict) else {}
    if raw_fallback:
        fallback_notes = str(raw_fallback.get("notes") or "Contact merchant staff.").strip()
        fallback = {
            "available": bool(raw_fallback.get("available", False)),
            "channel": str(raw_fallback.get("channel") or "none").strip(),
            "target": raw_fallback.get("target") if _nonempty_str(raw_fallback.get("target")) else None,
            "notes": fallback_notes,
        }
    else:
        phone = merchant_contact.get("phone")
        contact_url = merchant_contact.get("url")
        target = f"tel:{phone}" if _nonempty_str(phone) else (contact_url if _nonempty_str(contact_url) else None)
        channel = "phone" if _nonempty_str(phone) else ("contact_page" if _nonempty_str(contact_url) else "none")
        decision_notes = [
            str(dec["note"]).strip()
            for dec in referenced_decisions
            if _nonempty_str(dec.get("note"))
        ]
        fallback = {
            "available": target is not None,
            "channel": channel,
            "target": target,
            "notes": decision_notes[0] if decision_notes else (
                "Contact merchant staff during business hours." if target else "No staff fallback recorded."
            ),
        }

    return {
        "inputs": inputs,
        "material_terms": material_terms,
        "identity": identity,
        "consent_write_approval": consent,
        "staff_fallback": fallback,
    }


def _build_public_visibility(raw_vis: Any) -> dict[str, Any]:
    if not isinstance(raw_vis, dict):
        return {
            "approved_for_public_disclosure": False,
            "approved_by": None,
            "approved_at": None,
            "reason": "Awaiting explicit merchant public disclosure approval.",
        }
    approved = raw_vis.get("approved_for_public_disclosure") is True
    approved_by = raw_vis.get("approved_by").strip() if _nonempty_str(raw_vis.get("approved_by")) else None
    approved_at = raw_vis.get("approved_at").strip() if _nonempty_str(raw_vis.get("approved_at")) else None
    reason = (
        raw_vis.get("reason").strip()
        if _nonempty_str(raw_vis.get("reason"))
        else ("Approved by merchant." if approved else "Withheld from public disclosure.")
    )
    if approved and (not approved_by or not _is_iso_datetime(approved_at)):
        # Fail-closed if approval metadata is incomplete.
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


def build_capability_profile(
    directory: Path,
    *,
    approvals_path: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Build a deterministic internal capability-profile.json from Component 1 files."""
    notes: list[str] = []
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
    resolved_approvals_path = approvals_path or (directory / "disclosure-approvals.json")
    approvals = _load_optional(resolved_approvals_path, "disclosure-approvals.json")

    survey_findings_path = directory / "survey" / "findings.jsonl"
    if survey_findings_path.is_file():
        source_inputs["survey/findings.jsonl"] = {
            "present": True,
            "sha256": sha256_bytes(survey_findings_path.read_bytes()),
        }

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

    approvals_merchant = (approvals or {}).get("merchant") or {}
    merchant_name = (
        approvals_merchant.get("name")
        or ((bridge or {}).get("business") or {}).get("name")
        or "Unnamed Merchant"
    )
    raw_origin = approvals_merchant.get("origin") or ""
    norm_origin, _, origin_err = normalize_public_origin(raw_origin)
    merchant_origin = norm_origin if norm_origin and not origin_err else (
        raw_origin.strip() if isinstance(raw_origin, str) and raw_origin.strip() else "https://unconfigured.invalid"
    )

    merchant_contact: dict[str, str] = {}
    if isinstance(approvals_merchant.get("contact"), dict):
        for key in ("phone", "url", "hours"):
            val = approvals_merchant["contact"].get(key)
            if _nonempty_str(val):
                merchant_contact[key] = val.strip()

    raw_desk = approvals_merchant.get("desk_discovery") if isinstance(approvals_merchant.get("desk_discovery"), dict) else {}
    bridge_open_blocking = [
        str(item).strip()
        for item in ((bridge or {}).get("open_blocking") or [])
        if _nonempty_str(item)
    ]
    desk_discovery = {
        "has_act_desk": bool(raw_desk.get("has_act_desk", False)),
        "desk_origin": raw_desk.get("desk_origin").strip() if _nonempty_str(raw_desk.get("desk_origin")) else None,
        "desk_mcp_url": raw_desk.get("desk_mcp_url").strip() if _nonempty_str(raw_desk.get("desk_mcp_url")) else None,
        "bridge_present": bridge is not None,
        "bridge_open_blocking": bridge_open_blocking,
    }

    merchant: dict[str, Any] = {
        "name": str(merchant_name).strip(),
        "origin": merchant_origin,
        "source_mode": inventory.get("mode", "docs"),
        "read_at": str(inventory.get("read_at", "")).strip() or "unspecified",
        "desk_discovery": desk_discovery,
    }
    if merchant_contact:
        merchant["contact"] = merchant_contact

    # Assemble candidate journey specifications from disclosure-approvals.json or Component 1 actions.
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

    for jid in sorted(journey_specs, key=_journey_sort_key):
        spec = journey_specs[jid]
        requested_action_ids = [str(aid).strip() for aid in (spec.get("action_ids") or []) if _nonempty_str(aid)]
        matched_actions = [actions_by_id[aid] for aid in requested_action_ids if aid in actions_by_id]
        matched_marks = [marks_by_id[aid] for aid in requested_action_ids if aid in marks_by_id]

        # Collect decisions linked from map marks or explicitly cited on the journey spec.
        decision_ids: list[str] = []
        for mark_row in matched_marks:
            for ref in mark_row.get("decisions") or []:
                if ref != "scan" and ref in decisions_by_id and ref not in decision_ids:
                    decision_ids.append(ref)
        for ref in spec.get("decision_ids") or []:
            if ref in decisions_by_id and ref not in decision_ids:
                decision_ids.append(ref)
        referenced_decisions = [decisions_by_id[did] for did in decision_ids]

        # Build concrete source_evidence[] linking back to Component 1 artifacts.
        source_evidence: list[dict[str, Any]] = []
        for action in matched_actions:
            aid = action["id"]
            where = ", ".join(action.get("where") or [])
            source_evidence.append({
                "evidence_id": f"EV-{aid}-INV",
                "source_file": "inventory.json",
                "ref": f"{aid} ({where})" if where else aid,
                "source_digest": source_inputs["inventory.json"]["sha256"],
                "summary": (
                    f"{action['action']} (who={action['who']}, reached_today={action['reached_today']}, "
                    f"confidence={action['confidence']})."
                ),
            })
        for mark_row in matched_marks:
            aid = mark_row["id"]
            source_evidence.append({
                "evidence_id": f"EV-{aid}-MAP",
                "source_file": "map.json",
                "ref": f"{aid} (mark={mark_row['mark']})",
                "source_digest": source_inputs["map.json"]["sha256"],
                "summary": str(mark_row.get("reason") or f"Marked {mark_row['mark']} in enablement map.").strip(),
            })
        for dec in referenced_decisions:
            did = dec["id"]
            dec_note = f" Note: {dec['note'].strip()}" if _nonempty_str(dec.get("note")) else ""
            source_evidence.append({
                "evidence_id": f"EV-DEC-{did}",
                "source_file": "decisions.json",
                "ref": f"{did} (status={dec['status']})",
                "source_digest": source_inputs["decisions.json"]["sha256"],
                "summary": f"{dec.get('found', '').strip()}{dec_note}".strip() or f"Decision {did}.",
            })
        if bridge is not None and matched_actions:
            matched_ids = {a["id"] for a in matched_actions}
            for op in bridge.get("operations") or []:
                if isinstance(op, dict) and matched_ids & set(op.get("from_actions") or []):
                    source_evidence.append({
                        "evidence_id": f"EV-BRIDGE-OP-{op['name']}",
                        "source_file": "bridge.json",
                        "ref": f"operations.{op['name']} (status={op['status']})",
                        "source_digest": source_inputs["bridge.json"]["sha256"],
                        "summary": str(op.get("description") or op["name"]).strip(),
                    })
            for nb in bridge.get("not_built") or []:
                if isinstance(nb, dict) and nb.get("action") in matched_ids:
                    source_evidence.append({
                        "evidence_id": f"EV-BRIDGE-NB-{nb['action']}",
                        "source_file": "bridge.json",
                        "ref": f"not_built.{nb['action']} (mark={nb['mark']})",
                        "source_digest": source_inputs["bridge.json"]["sha256"],
                        "summary": str(nb.get("why") or "Deferred to approval chapter.").strip(),
                    })

        inspected_urls: list[str] = []
        for idx, raw_url in enumerate(spec.get("inspected_urls") or [], start=1):
            if _nonempty_str(raw_url):
                url_clean = raw_url.strip()
                inspected_urls.append(url_clean)
                source_evidence.append({
                    "evidence_id": f"EV-URL-{jid.upper()}-{idx}",
                    "source_file": "inspected_url",
                    "ref": url_clean,
                    "source_digest": sha256_bytes(url_clean.encode("utf-8")),
                    "summary": f"Observed public URL for journey '{jid}'.",
                })

        # Build candidate interfaces (preserved in internal profile so export-trace
        # can audit rejected admin/private URLs fail-closed).
        interfaces: list[dict[str, Any]] = []
        if isinstance(spec.get("interfaces"), list):
            for raw_iface in spec["interfaces"]:
                if not isinstance(raw_iface, dict):
                    continue
                kind = raw_iface.get("kind")
                if kind not in INTERFACE_KINDS:
                    continue
                auth_mech = raw_iface.get("auth_mechanism", "none")
                if auth_mech not in AUTH_MECHANISMS:
                    auth_mech = "none"
                interfaces.append({
                    "kind": kind,
                    "url": raw_iface.get("url").strip() if _nonempty_str(raw_iface.get("url")) else None,
                    "description": str(raw_iface.get("description") or f"{kind} interface for {jid}.").strip(),
                    "auth_active": bool(raw_iface.get("auth_active", False)),
                    "auth_mechanism": auth_mech,
                    "source_action_ids": [a["id"] for a in matched_actions],
                })
        elif matched_actions:
            for action in matched_actions:
                kind = _default_interface_kind(action)
                interfaces.append({
                    "kind": kind,
                    "url": None,
                    "description": str(action.get("action") or f"{jid} action").strip(),
                    "auth_active": False,
                    "auth_mechanism": "staff_channel" if kind == "staff_handoff" else "none",
                    "source_action_ids": [action["id"]],
                })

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
        )
        requirements = _build_requirements(spec, matched_actions, referenced_decisions, merchant_contact, status)
        public_visibility = _build_public_visibility(spec.get("public_visibility"))

        title = (
            spec.get("title").strip()
            if _nonempty_str(spec.get("title"))
            else (matched_actions[0]["action"].strip() if matched_actions else f"Journey: {jid}")
        )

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
        "artifact_guarantee": ARTIFACT_GUARANTEE,
        "merchant": merchant,
        "source_inputs": source_inputs,
        "journeys": journeys,
    }
    return profile, notes


def render_agent_instructions(public_profile: dict[str, Any]) -> str:
    """Render concise, protocol-free plain-language instructions from a public profile."""
    merchant = public_profile["merchant"]
    lines = [
        f"# Agent instructions: {merchant['name']}",
        "",
        f"- **Serving origin:** `{merchant['origin']}`",
        "- **Artifact guarantee:** Spec-valid merchant capability declaration only; "
        "not proof that any assistant discovered it or completed a live transaction.",
        "- **Discovery note:** Do not assume any assistant auto-discovers this file. "
        "Merchants may link or paste it in public help pages or developer docs without "
        "installing a booking desk or supporting a discovery protocol.",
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
        lines.extend(("## Merchant contact", "", "- " + " | ".join(parts), ""))

    journeys = public_profile.get("journeys") or []
    lines.extend(("## Journeys", ""))
    if not journeys:
        lines.extend((
            "No publicly approved, evidence-grounded journeys are available for external disclosure.",
            "",
        ))
        return "\n".join(lines)

    for journey in journeys:
        jid = journey["journey_id"]
        status = journey["status"]
        vlevel = journey["verification_level"]
        lines.append(f"### {jid}: {journey['title']}")
        lines.append("")
        lines.append(f"- **Status:** `{status}` (verification level: `{vlevel}`)")

        if status == "supported":
            lines.append("- **Interfaces:**")
            for iface in journey["interfaces"]:
                url_part = f" — {iface['url']}" if iface.get("url") else ""
                auth_part = (
                    f"auth active ({iface['auth_mechanism']})"
                    if iface.get("auth_active")
                    else "no active OAuth/API auth claimed"
                )
                lines.append(f"  - `{iface['kind']}`{url_part}: {iface['description']} ({auth_part})")
        elif status == "intentional_human_handoff":
            fb = journey["requirements"]["staff_fallback"]
            target_text = f" ({fb['target']})" if fb.get("target") else ""
            lines.append(
                f"- **Human handoff:** Intentionally handled by staff via `{fb['channel']}`{target_text}. "
                f"{fb['notes']}"
            )
        elif status == "unsupported":
            lines.append("- **Availability:** Explicitly unsupported. Do not invent a workflow or route.")
        else:
            lines.append("- **Availability:** Unknown. Do not guess, fabricate routes, or assume support.")

        req = journey["requirements"]
        if req["inputs"]:
            lines.append("- **Required inputs:** " + ", ".join(f"`{item}`" for item in req["inputs"]))
        terms = req["material_terms"]
        lines.append(
            "- **Material terms:** "
            f"Price: {terms['price']}; "
            f"Tax & fees: {terms['tax_and_fees']}; "
            f"Deposit: {terms['deposit']}; "
            f"Cancellation/change: {terms['cancellation_change_policy']}; "
            f"Waivers/eligibility: {terms['waivers_and_eligibility']}"
        )
        ident = req["identity"]
        lines.append(f"- **Identity:** `{ident['kind']}` (required={str(ident['required']).lower()}) — {ident['details']}")
        consent = req["consent_write_approval"]
        lines.append(
            f"- **Write/consent approval:** `{consent['mechanism']}` "
            f"(required={str(consent['required']).lower()}) — {consent['notes']}"
        )
        if status != "intentional_human_handoff":
            fb = req["staff_fallback"]
            if fb["available"]:
                target_text = f" ({fb['target']})" if fb.get("target") else ""
                lines.append(f"- **Staff fallback:** `{fb['channel']}`{target_text} — {fb['notes']}")
            else:
                lines.append(f"- **Staff fallback:** unavailable — {fb['notes']}")
        lines.append("")

    return "\n".join(lines)


def export_capability_profile(
    internal_profile: dict[str, Any],
    *,
    desk_poppy: dict[str, Any] | None = None,
    adapter: PoppyAdapter | None = None,
) -> dict[str, Any]:
    """Fail-closed export from internal profile -> public artifacts + Poppy draft + trace."""
    redactions: list[dict[str, str]] = []
    journey_traces: list[dict[str, Any]] = []
    public_journeys: list[dict[str, Any]] = []

    profile_copy = deepcopy(internal_profile)
    merchant = profile_copy["merchant"]

    # Validate merchant origin strictly for public export.
    norm_origin, _, origin_err = normalize_public_origin(merchant.get("origin", ""))
    if norm_origin and not origin_err:
        merchant["origin"] = norm_origin

    # Sanitize merchant name and optional contact fields.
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
            ok, reason = validate_public_url(merchant["contact"]["url"], allow_tel=False)
            if ok:
                sanitized_contact["url"] = merchant["contact"]["url"]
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

    rejected_interface_count = 0

    for journey in profile_copy.get("journeys") or []:
        jid = journey["journey_id"]
        evidence = journey.get("source_evidence") or []
        visibility = journey.get("public_visibility") or {}
        approved = visibility.get("approved_for_public_disclosure") is True
        exclusion_reasons: list[str] = []
        interface_traces: list[dict[str, Any]] = []

        if not evidence:
            exclusion_reasons.append("missing_source_evidence")
        if not approved:
            exclusion_reasons.append("not_approved_for_public_disclosure")
        elif not _nonempty_str(visibility.get("approved_by")) or not _is_iso_datetime(visibility.get("approved_at")):
            exclusion_reasons.append("incomplete_disclosure_approval_metadata")

        # Always inspect interfaces so audit trace records rejected admin/private URLs even if excluded.
        safe_interfaces: list[dict[str, Any]] = []
        for idx, iface in enumerate(journey.get("interfaces") or []):
            kind = iface.get("kind")
            url = iface.get("url")
            allow_tel = kind == "staff_handoff"
            if url is None:
                if kind == "staff_handoff":
                    safe_iface = deepcopy(iface)
                    safe_iface["description"] = scan_and_redact_text(
                        safe_iface["description"], f"journeys.{jid}.interfaces[{idx}].description", redactions
                    )
                    safe_interfaces.append(safe_iface)
                    interface_traces.append({
                        "kind": kind,
                        "url": None,
                        "decision": "exported" if not exclusion_reasons else "excluded_with_journey",
                        "reason": "staff_handoff_without_url",
                    })
                else:
                    rejected_interface_count += 1
                    interface_traces.append({
                        "kind": kind,
                        "url": None,
                        "decision": "rejected",
                        "reason": "missing_public_url_for_non_staff_interface",
                    })
                continue

            ok, url_reason = validate_public_url(url, allow_tel=allow_tel)
            if not ok:
                rejected_interface_count += 1
                interface_traces.append({
                    "kind": kind,
                    "redacted_url": redact_url_for_trace(url),
                    "decision": "rejected",
                    "reason": url_reason,
                })
                continue

            safe_iface = deepcopy(iface)
            safe_iface["description"] = scan_and_redact_text(
                safe_iface["description"], f"journeys.{jid}.interfaces[{idx}].description", redactions
            )
            safe_interfaces.append(safe_iface)
            interface_traces.append({
                "kind": kind,
                "url": url,
                "decision": "exported" if not exclusion_reasons else "excluded_with_journey",
                "reason": url_reason,
            })

        if journey["status"] == "supported" and not safe_interfaces:
            exclusion_reasons.append("no_valid_public_interface_after_filtering")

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
            ok, reason = validate_public_url(req["staff_fallback"]["target"], allow_tel=True)
            if not ok:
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

        # Sanitize evidence summaries and drop any unsafe inspected URL references.
        clean_evidence: list[dict[str, Any]] = []
        for idx, ev in enumerate(clean_journey["source_evidence"]):
            ev_copy = deepcopy(ev)
            ev_copy["summary"] = scan_and_redact_text(
                ev_copy["summary"], f"journeys.{jid}.source_evidence[{idx}].summary", redactions
            )
            ev_copy["ref"] = scan_and_redact_text(
                ev_copy["ref"], f"journeys.{jid}.source_evidence[{idx}].ref", redactions
            )
            clean_evidence.append(ev_copy)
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
        "artifact_guarantee": ARTIFACT_GUARANTEE,
        "merchant": merchant,
        "source_inputs": profile_copy["source_inputs"],
        "journeys": public_journeys,
    }

    public_errors = validate_capability_profile(public_profile, public=True)
    if public_errors:
        raise ValueError("public capability profile failed fail-closed validation: " + "; ".join(public_errors))

    instructions_md = render_agent_instructions(public_profile)

    poppy_adapter = adapter or PoppyAdapter()
    poppy_result: AdapterResult = poppy_adapter.export(public_profile, desk_poppy=desk_poppy)

    export_trace = {
        "trace_version": SCHEMA_VERSION,
        "merchant_origin": merchant["origin"],
        "source_inputs": profile_copy["source_inputs"],
        "profile_digest": sha256_json(internal_profile),
        "public_profile_digest": sha256_json(public_profile),
        "before_summary": {
            "candidate_journey_count": len(internal_profile.get("journeys") or []),
            "candidate_interface_count": sum(
                len(j.get("interfaces") or []) for j in (internal_profile.get("journeys") or [])
            ),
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
            "output_file": poppy_result.output_filename if poppy_result.document is not None else None,
            "auto_published": poppy_result.auto_published,
            "status": poppy_result.status,
            "reconciliation": poppy_result.reconciliation,
            "field_mappings": poppy_result.field_mappings,
            "omitted_claims": poppy_result.omitted_claims,
            "refusal_reasons": poppy_result.refusal_reasons,
        },
    }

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


def _scan_object_strings(value: Any, path: str, errors: list[str], *, check_emails: bool) -> None:
    if isinstance(value, str):
        for rule in find_text_secrets(value):
            errors.append(f"{path}: contains secret-shaped content ({rule})")
        if check_emails:
            for _ in find_disallowed_emails(value):
                errors.append(f"{path}: contains email outside approved safe domains")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _scan_object_strings(item, f"{path}[{idx}]", errors, check_emails=check_emails)
    elif isinstance(value, dict):
        for key, item in value.items():
            _scan_object_strings(item, f"{path}.{key}", errors, check_emails=check_emails)


def validate_capability_profile(data: Any, *, public: bool = False) -> list[str]:
    """Validate an internal or public capability profile against schema + fail-closed rules."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["/: expected JSON object"]

    expected_top = {
        "schema_version", "artifact_kind", "artifact_guarantee",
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
    if data.get("artifact_guarantee") != ARTIFACT_GUARANTEE:
        errors.append(f"/artifact_guarantee: expected {ARTIFACT_GUARANTEE!r}")

    merchant = data.get("merchant")
    if not isinstance(merchant, dict):
        errors.append("/merchant: expected object")
    else:
        allowed_merchant = {"name", "origin", "source_mode", "read_at", "contact", "desk_discovery"}
        for key in sorted(set(merchant) - allowed_merchant):
            errors.append(f"/merchant/{key}: unexpected field")
        for key in ("name", "origin", "read_at"):
            if not _nonempty_str(merchant.get(key)):
                errors.append(f"/merchant/{key}: expected non-empty string")
        if merchant.get("source_mode") not in ("code", "docs"):
            errors.append("/merchant/source_mode: expected 'code' or 'docs'")
        if _nonempty_str(merchant.get("origin")):
            _, _, origin_err = normalize_public_origin(merchant["origin"])
            if origin_err and public:
                errors.append(f"/merchant/origin: {origin_err}")
            elif not merchant["origin"].startswith("https://"):
                errors.append("/merchant/origin: must start with https://")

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
        if journey.get("verification_level") not in VERIFICATION_LEVELS:
            errors.append(f"{at}/verification_level: invalid verification_level")

        interfaces = journey.get("interfaces")
        if not isinstance(interfaces, list):
            errors.append(f"{at}/interfaces: expected array")
        else:
            if public and status == "supported" and not interfaces:
                errors.append(f"{at}/interfaces: supported public journey must have at least one valid interface")
            for i_idx, iface in enumerate(interfaces):
                iat = f"{at}/interfaces/{i_idx}"
                if not isinstance(iface, dict):
                    errors.append(f"{iat}: expected object")
                    continue
                if iface.get("kind") not in INTERFACE_KINDS:
                    errors.append(f"{iat}/kind: invalid interface kind")
                if not _nonempty_str(iface.get("description")):
                    errors.append(f"{iat}/description: expected non-empty string")
                if type(iface.get("auth_active")) is not bool:
                    errors.append(f"{iat}/auth_active: expected boolean")
                if iface.get("auth_mechanism") not in AUTH_MECHANISMS:
                    errors.append(f"{iat}/auth_mechanism: invalid auth_mechanism")
                if public:
                    url = iface.get("url")
                    allow_tel = iface.get("kind") == "staff_handoff"
                    if url is None and not allow_tel:
                        errors.append(f"{iat}/url: non-staff public interface requires a valid https:// URL")
                    elif url is not None:
                        ok, reason = validate_public_url(url, allow_tel=allow_tel)
                        if not ok:
                            errors.append(f"{iat}/url: {reason}")

        req = journey.get("requirements")
        if not isinstance(req, dict):
            errors.append(f"{at}/requirements: expected object")
        else:
            terms = req.get("material_terms")
            if not isinstance(terms, dict) or set(terms) != set(MATERIAL_TERM_KEYS):
                errors.append(f"{at}/requirements/material_terms: must contain exact keys {MATERIAL_TERM_KEYS}")
            else:
                for tkey in MATERIAL_TERM_KEYS:
                    if not _nonempty_str(terms.get(tkey)):
                        errors.append(f"{at}/requirements/material_terms/{tkey}: expected non-empty string")
            ident = req.get("identity")
            if not isinstance(ident, dict) or ident.get("kind") not in IDENTITY_KINDS or type(ident.get("required")) is not bool:
                errors.append(f"{at}/requirements/identity: invalid identity object")
            consent = req.get("consent_write_approval")
            if (
                not isinstance(consent, dict)
                or consent.get("mechanism") not in CONSENT_MECHANISMS
                or type(consent.get("required")) is not bool
            ):
                errors.append(f"{at}/requirements/consent_write_approval: invalid consent object")
            fb = req.get("staff_fallback")
            if not isinstance(fb, dict) or type(fb.get("available")) is not bool or not _nonempty_str(fb.get("channel")):
                errors.append(f"{at}/requirements/staff_fallback: invalid staff_fallback object")

        evidence = journey.get("source_evidence")
        if not isinstance(evidence, list):
            errors.append(f"{at}/source_evidence: expected array")
        else:
            if public and not evidence:
                errors.append(f"{at}/source_evidence: public journey requires at least one source_evidence entry")
            for e_idx, ev in enumerate(evidence):
                eat = f"{at}/source_evidence/{e_idx}"
                if not isinstance(ev, dict):
                    errors.append(f"{eat}: expected object")
                    continue
                if ev.get("source_file") not in EVIDENCE_SOURCES:
                    errors.append(f"{eat}/source_file: invalid source_file")
                if not _nonempty_str(ev.get("evidence_id")) or not _nonempty_str(ev.get("ref")):
                    errors.append(f"{eat}: evidence_id and ref required")
                if not isinstance(ev.get("source_digest"), str) or not SHA256_RE.fullmatch(ev["source_digest"]):
                    errors.append(f"{eat}/source_digest: expected sha256:<64 hex>")
                if not _nonempty_str(ev.get("summary")):
                    errors.append(f"{eat}/summary: expected non-empty string")

        vis = journey.get("public_visibility")
        if not isinstance(vis, dict):
            errors.append(f"{at}/public_visibility: expected object")
        else:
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

    if public:
        _scan_object_strings(data, "", errors, check_emails=True)

    return errors


def validate_verification_result(data: Any) -> list[str]:
    """Validate an attachable runtime verification-result.json offline."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["/: expected JSON object"]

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

    _scan_object_strings(data, "", errors, check_emails=True)
    return errors
