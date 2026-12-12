"""Poppy 1.0 draft exporter and ACT desk reconciliation (stdlib only).

Conforms offline to this repository's ACT desk Poppy 1.0 subset
(desk/actdesk/server.py) and reconciles cleanly with ACT desk's
GET /.well-known/poppy.json route without inventing fields, marking inactive
auth as active, echoing unsafe snapshot URLs, or auto-publishing.
"""

from __future__ import annotations

import re
from typing import Any

from . import AdapterResult
from .url_safety import (
    CREDENTIAL_QUERY_KEYS,
    PRIVATE_HOST_SUFFIXES,
    PRIVATE_PATH_SEGMENTS,
    find_disallowed_emails,
    find_text_secrets,
    find_unsafe_embedded_urls,
    normalize_public_origin,
    normalize_public_url,
    validate_public_url,
)

POPPY_VERSION = "1.0"
POPPY_API_TYPES = {"existing_mcp": "mcp", "existing_api": "rest"}
ALLOWED_TOP_LEVEL_KEYS = frozenset({"protocol_version", "organization", "apis"})
ALLOWED_ORG_KEYS = frozenset({"name", "domain"})
ALLOWED_API_KEYS = frozenset({"type", "url", "description"})
DECISION_ID_RE = re.compile(r"^[A-Z]{1,8}-[0-9]{1,4}$")
ALLOWED_API_TYPE_VALUES = frozenset({"mcp", "rest"})
AUTH_SCOPE_KEYS = frozenset({"auth", "scopes", "scope", "oauth", "oauth2", "security", "authentication", "authorization"})

__all__ = [
    "ALLOWED_API_KEYS",
    "ALLOWED_API_TYPE_VALUES",
    "ALLOWED_ORG_KEYS",
    "ALLOWED_TOP_LEVEL_KEYS",
    "CREDENTIAL_QUERY_KEYS",
    "POPPY_API_TYPES",
    "POPPY_VERSION",
    "PRIVATE_HOST_SUFFIXES",
    "PRIVATE_PATH_SEGMENTS",
    "PoppyAdapter",
    "normalize_public_origin",
    "reconcile_with_act_desk",
]


def _extract_profile_auth_by_url(public_profile: dict[str, Any]) -> dict[str, tuple[bool, str]]:
    """Map canonical public API/MCP URLs -> (auth_active, auth_mechanism) from profile."""
    result: dict[str, tuple[bool, str]] = {}
    for journey in public_profile.get("journeys") or []:
        if not isinstance(journey, dict):
            continue
        for iface in journey.get("interfaces") or []:
            if not isinstance(iface, dict):
                continue
            url = iface.get("url")
            if isinstance(url, str):
                canon, _ = normalize_public_url(url, allow_tel=False, allow_fragment=False)
                if canon and type(iface.get("auth_active")) is bool:
                    result[canon] = (iface["auth_active"], str(iface.get("auth_mechanism", "none")))
    return result


def reconcile_with_act_desk(
    draft: dict[str, Any] | None,
    public_profile: dict[str, Any],
    desk_poppy: dict[str, Any] | None = None,
    desk_discovery: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile a Poppy 1.0 draft with ACT desk's /.well-known/poppy.json route.

    Enforces bridge blocker checks before standalone_no_desk, validates desk
    snapshot shape and URLs strictly, verifies configured desk origin/endpoint
    agreement before allowing separate-host reconciliation, flags unknown or
    contradictory auth/scope declarations, and emits sanitized conflict
    summaries only (never echoing raw snapshot URLs or tokens).
    """
    merchant = public_profile.get("merchant") or {}
    discovery = desk_discovery if isinstance(desk_discovery, dict) else (merchant.get("desk_discovery") or {})
    raw_draft_origin = merchant.get("origin")
    draft_origin, draft_domain, _ = normalize_public_origin(raw_draft_origin) if raw_draft_origin else (None, None, None)

    raw_has_desk = discovery.get("has_act_desk", False)
    has_desk = (raw_has_desk is True) or desk_poppy is not None
    bridge_open = [
        str(item).strip()
        for item in (discovery.get("bridge_open_blocking") or [])
        if isinstance(item, str) and item.strip()
    ]
    conflicts: list[dict[str, Any]] = []

    # Check bridge blockers BEFORE returning standalone_no_desk so incomplete bridge
    # claims never silently masquerade as standalone.
    if bridge_open:
        # Name only decision-ID-shaped entries (e.g. OH-05); never echo free text.
        named = sorted({item for item in bridge_open if DECISION_ID_RE.fullmatch(item)})
        named_part = f" ({', '.join(named)})" if named else ""
        conflicts.append({
            "code": "bridge_has_open_blocking",
            "field": "bridge.open_blocking",
            "summary": f"Bridge specification still has {len(bridge_open)} unresolved blocking decision(s){named_part}.",
        })

    if not has_desk:
        if conflicts:
            return {
                "status": "conflict_requires_owner_resolution",
                "desk_origin": None,
                "draft_origin": draft_origin,
                "conflicts": conflicts,
                "guidance": (
                    "Resolve open blocking decisions in bridge.json before publishing a Poppy discovery draft."
                ),
            }
        return {
            "status": "standalone_no_desk",
            "desk_origin": None,
            "draft_origin": draft_origin,
            "conflicts": [],
            "guidance": (
                "Merchant does not run an ACT desk. Publish poppy.draft.json manually at "
                "/.well-known/poppy.json only after owner review."
            ),
        }

    # A declared desk can only be reconciled against the desk's own served snapshot.
    if desk_poppy is None:
        conflicts.append({
            "code": "desk_snapshot_not_supplied",
            "field": "desk_poppy",
            "summary": (
                "An ACT desk is declared but no snapshot of its /.well-known/poppy.json was supplied, "
                "so the draft cannot be checked against it."
            ),
        })

    # Validate configured desk_discovery URLs strictly.
    raw_cfg_origin = discovery.get("desk_origin")
    cfg_desk_origin: str | None = None
    cfg_desk_domain: str | None = None
    if isinstance(raw_cfg_origin, str) and raw_cfg_origin.strip():
        norm_o, norm_d, err = normalize_public_origin(raw_cfg_origin.strip())
        if err or not norm_o or not norm_d:
            conflicts.append({
                "code": "unsafe_desk_url_rejected",
                "field": "desk_discovery.desk_origin",
                "summary": "Configured ACT desk origin is invalid or points to a non-public host.",
            })
        else:
            cfg_desk_origin, cfg_desk_domain = norm_o, norm_d

    raw_cfg_mcp = discovery.get("desk_mcp_url")
    cfg_desk_mcp: str | None = None
    if isinstance(raw_cfg_mcp, str) and raw_cfg_mcp.strip():
        canon_mcp, reason = normalize_public_url(raw_cfg_mcp.strip(), allow_tel=False, allow_fragment=False)
        if canon_mcp is None:
            conflicts.append({
                "code": "unsafe_desk_url_rejected",
                "field": "desk_discovery.desk_mcp_url",
                "summary": f"Configured ACT desk MCP URL was rejected ({reason}).",
            })
        else:
            cfg_desk_mcp = canon_mcp

    snapshot_origin: str | None = None
    snapshot_domain: str | None = None
    snapshot_name: str | None = None
    snapshot_apis: list[tuple[str, str]] = []
    snapshot_mcp_urls: set[str] = set()
    profile_auth_by_url = _extract_profile_auth_by_url(public_profile)

    if desk_poppy is not None:
        if not isinstance(desk_poppy, dict):
            conflicts.append({
                "code": "desk_snapshot_invalid",
                "field": "desk_poppy",
                "summary": "Desk Poppy snapshot must be a JSON object.",
            })
        else:
            extra_top = sorted(set(desk_poppy) - ALLOWED_TOP_LEVEL_KEYS)
            if extra_top:
                conflicts.append({
                    "code": "desk_snapshot_invalid",
                    "field": "desk_poppy",
                    "summary": f"Desk Poppy snapshot contains unexpected top-level field(s): {', '.join(extra_top)}.",
                })
            if desk_poppy.get("protocol_version") != POPPY_VERSION:
                conflicts.append({
                    "code": "desk_snapshot_invalid",
                    "field": "protocol_version",
                    "summary": "Desk Poppy snapshot protocol_version must be '1.0'.",
                })

            org = desk_poppy.get("organization")
            if not isinstance(org, dict):
                conflicts.append({
                    "code": "desk_snapshot_invalid",
                    "field": "organization",
                    "summary": "Desk Poppy snapshot is missing a valid organization object.",
                })
            else:
                extra_org = sorted(set(org) - ALLOWED_ORG_KEYS)
                if extra_org:
                    conflicts.append({
                        "code": "desk_snapshot_invalid",
                        "field": "organization",
                        "summary": f"Desk Poppy snapshot organization contains unexpected field(s): {', '.join(extra_org)}.",
                    })
                raw_name = org.get("name")
                if not isinstance(raw_name, str) or not raw_name.strip():
                    conflicts.append({
                        "code": "desk_snapshot_invalid",
                        "field": "organization.name",
                        "summary": "Desk Poppy snapshot is missing organization.name.",
                    })
                else:
                    snapshot_name = raw_name.strip()

                raw_domain = org.get("domain")
                if not isinstance(raw_domain, str) or not raw_domain.strip():
                    conflicts.append({
                        "code": "desk_snapshot_invalid",
                        "field": "organization.domain",
                        "summary": "Desk Poppy snapshot is missing organization.domain.",
                    })
                else:
                    snap_o, snap_d, snap_err = normalize_public_origin(f"https://{raw_domain.strip()}")
                    if snap_err or not snap_o or not snap_d:
                        conflicts.append({
                            "code": "unsafe_desk_url_rejected",
                            "field": "organization.domain",
                            "summary": "Desk Poppy snapshot organization.domain is invalid or non-public.",
                        })
                    else:
                        snapshot_origin, snapshot_domain = snap_o, snap_d

            raw_apis = desk_poppy.get("apis")
            if raw_apis is not None:
                if not isinstance(raw_apis, list):
                    conflicts.append({
                        "code": "desk_snapshot_invalid",
                        "field": "apis",
                        "summary": "Desk Poppy snapshot apis field must be an array.",
                    })
                else:
                    for idx, entry in enumerate(raw_apis):
                        if not isinstance(entry, dict):
                            conflicts.append({
                                "code": "desk_snapshot_invalid",
                                "field": f"apis[{idx}]",
                                "summary": f"Desk Poppy snapshot apis[{idx}] must be an object.",
                            })
                            continue
                        entry_type = entry.get("type")
                        entry_url = entry.get("url")
                        entry_desc = entry.get("description")
                        if not isinstance(entry_desc, str) or not entry_desc.strip():
                            conflicts.append({
                                "code": "desk_snapshot_invalid",
                                "field": f"apis[{idx}].description",
                                "summary": f"Desk Poppy snapshot apis[{idx}] is missing a non-empty description.",
                            })
                        if not isinstance(entry_type, str) or entry_type not in ALLOWED_API_TYPE_VALUES:
                            conflicts.append({
                                "code": "desk_snapshot_invalid",
                                "field": f"apis[{idx}].type",
                                "summary": f"Desk Poppy snapshot apis[{idx}] has an unsupported API type.",
                            })
                        canon_url: str | None = None
                        if not isinstance(entry_url, str) or not entry_url.strip():
                            conflicts.append({
                                "code": "desk_snapshot_invalid",
                                "field": f"apis[{idx}].url",
                                "summary": f"Desk Poppy snapshot apis[{idx}] is missing a valid URL.",
                            })
                        else:
                            canon_url, url_reason = normalize_public_url(
                                entry_url.strip(), allow_tel=False, allow_fragment=False
                            )
                            if canon_url is None:
                                conflicts.append({
                                    "code": "unsafe_desk_url_rejected",
                                    "field": f"apis[{idx}].url",
                                    "summary": f"Desk Poppy snapshot apis[{idx}] URL was rejected ({url_reason}).",
                                })
                            elif isinstance(entry_type, str) and entry_type in ALLOWED_API_TYPE_VALUES:
                                snapshot_apis.append((entry_type, canon_url))
                                if entry_type == "mcp":
                                    snapshot_mcp_urls.add(canon_url)

                        # Detect unknown or contradictory auth/scope declarations on snapshot endpoints.
                        extra_api_keys = set(entry) - ALLOWED_API_KEYS
                        auth_keys_present = sorted(extra_api_keys & AUTH_SCOPE_KEYS)
                        other_extra_keys = sorted(extra_api_keys - AUTH_SCOPE_KEYS)
                        if auth_keys_present:
                            grounded = profile_auth_by_url.get(canon_url) if canon_url else None
                            detail_reason = (
                                "contradicts grounded profile auth evidence"
                                if grounded is not None
                                else "is ungrounded in ACT desk Poppy 1.0 subset or profile evidence"
                            )
                            conflicts.append({
                                "code": "desk_auth_scope_conflict",
                                "field": f"apis[{idx}]",
                                "summary": (
                                    f"Desk Poppy snapshot apis[{idx}] declares auth/scope field(s) "
                                    f"({', '.join(auth_keys_present)}) that {detail_reason}."
                                ),
                            })
                        elif other_extra_keys:
                            conflicts.append({
                                "code": "desk_snapshot_invalid",
                                "field": f"apis[{idx}]",
                                "summary": (
                                    f"Desk Poppy snapshot apis[{idx}] contains unexpected field(s): "
                                    f"{', '.join(other_extra_keys)}."
                                ),
                            })

            # Compare configured desk origin and MCP endpoint against snapshot BEFORE
            # allowing genuine separate-host reconciliation.
            if cfg_desk_domain and snapshot_domain and cfg_desk_domain != snapshot_domain:
                conflicts.append({
                    "code": "desk_origin_mismatch",
                    "field": "organization.domain",
                    "summary": "Configured ACT desk origin does not match desk snapshot organization.domain.",
                })
            if cfg_desk_mcp and cfg_desk_mcp not in snapshot_mcp_urls:
                conflicts.append({
                    "code": "desk_endpoint_mismatch",
                    "field": "apis",
                    "summary": "Configured ACT desk MCP endpoint URL does not match any MCP endpoint in the desk snapshot.",
                })

    # Determine effective safe desk origin/domain and APIs for same-origin comparison.
    effective_desk_origin = snapshot_origin or cfg_desk_origin
    effective_desk_domain = snapshot_domain or cfg_desk_domain
    effective_desk_apis = list(snapshot_apis)
    if desk_poppy is None:
        if cfg_desk_mcp:
            effective_desk_apis.append(("mcp", cfg_desk_mcp))
        elif cfg_desk_origin:
            effective_desk_apis.append(("mcp", cfg_desk_origin.rstrip("/") + "/mcp"))

    if draft is None:
        return {
            "status": "conflict_requires_owner_resolution" if conflicts else "reconciled_with_act_desk",
            "desk_origin": effective_desk_origin,
            "draft_origin": draft_origin,
            "conflicts": conflicts,
            "guidance": (
                "No Poppy draft emitted; resolve any desk or bridge conflicts and keep ACT desk's "
                "/.well-known/poppy.json as the single source."
            ),
        }

    draft_apis = [
        (entry["type"], entry["url"])
        for entry in (draft.get("apis") or [])
        if isinstance(entry, dict) and isinstance(entry.get("type"), str) and isinstance(entry.get("url"), str)
    ]

    same_origin = bool(
        draft_domain
        and (
            (snapshot_domain and snapshot_domain == draft_domain)
            or (cfg_desk_domain and cfg_desk_domain == draft_domain)
        )
    )
    if same_origin:
        if snapshot_name and snapshot_name != draft["organization"]["name"]:
            conflicts.append({
                "code": "organization_name_mismatch",
                "field": "organization.name",
                "summary": "ACT desk snapshot organization.name differs from the draft organization.name on the serving origin.",
            })
        desk_set = sorted(set(effective_desk_apis))
        draft_set = sorted(set(draft_apis))
        if desk_set != draft_set:
            conflicts.append({
                "code": "same_origin_apis_mismatch",
                "field": "apis",
                "summary": (
                    f"ACT desk snapshot API endpoints differ from draft endpoints on the serving origin "
                    f"(desk_count={len(desk_set)}, draft_count={len(draft_set)})."
                ),
            })

    if conflicts:
        return {
            "status": "conflict_requires_owner_resolution",
            "desk_origin": effective_desk_origin,
            "draft_origin": draft_origin,
            "conflicts": conflicts,
            "guidance": (
                "Owner must reconcile the single /.well-known/poppy.json served on this origin "
                "(or align configured ACT desk origin, endpoints, and auth declarations) before publishing."
            ),
        }

    if same_origin:
        guidance = (
            f"Draft matches ACT desk's /.well-known/poppy.json on {draft_domain}. "
            "Serve only one authoritative /.well-known/poppy.json on that origin."
        )
    else:
        guidance = (
            f"ACT desk runs on a separate verified origin ({effective_desk_origin or 'unassigned'}) from the main site "
            f"({draft_origin}). Both origins may serve non-overlapping /.well-known/poppy.json files "
            "after owner review."
        )

    return {
        "status": "reconciled_with_act_desk",
        "desk_origin": effective_desk_origin,
        "draft_origin": draft_origin,
        "conflicts": [],
        "guidance": guidance,
    }


class PoppyAdapter:
    """Narrow Poppy 1.0 draft exporter (does not invent fields or auto-publish)."""

    name = "poppy"
    protocol_version = POPPY_VERSION
    output_filename = "poppy.draft.json"

    def export(
        self,
        public_profile: dict[str, Any],
        *,
        desk_poppy: dict[str, Any] | None = None,
        desk_discovery: dict[str, Any] | None = None,
    ) -> AdapterResult:
        refusal_reasons: list[str] = []
        omitted_claims: list[dict[str, Any]] = []
        field_mappings: list[dict[str, Any]] = []

        if public_profile.get("artifact_kind") != "public_capability_profile":
            refusal_reasons.append("input_profile_is_not_public_capability_profile")

        merchant = public_profile.get("merchant") or {}
        merchant_name = merchant.get("name")
        if not isinstance(merchant_name, str) or not merchant_name.strip():
            refusal_reasons.append("missing_merchant_name")

        raw_origin = merchant.get("origin")
        if raw_origin is None or (isinstance(raw_origin, str) and not raw_origin.strip()):
            normalized_origin, domain, origin_err = None, None, "missing_serving_origin"
            refusal_reasons.append("missing_serving_origin")
        else:
            normalized_origin, domain, origin_err = normalize_public_origin(raw_origin)
            if origin_err or not normalized_origin or not domain:
                refusal_reasons.append(f"invalid_serving_origin: {origin_err}")

        journeys = public_profile.get("journeys")
        if not isinstance(journeys, list) or not journeys:
            refusal_reasons.append("no_publicly_approved_journeys")

        if refusal_reasons:
            reconciliation = reconcile_with_act_desk(
                None, public_profile, desk_poppy, desk_discovery=desk_discovery
            )
            return AdapterResult(
                adapter_name=self.name,
                protocol_version=self.protocol_version,
                output_filename=self.output_filename,
                status="refused",
                document=None,
                reconciliation=reconciliation,
                field_mappings=field_mappings,
                omitted_claims=omitted_claims,
                refusal_reasons=refusal_reasons,
                auto_published=False,
            )

        # Deduplicate real API/MCP endpoints by (type, url) while collecting supported journeys.
        api_index: dict[tuple[str, str], dict[str, Any]] = {}
        for journey in journeys:
            jid = journey["journey_id"]
            status = journey["status"]
            visibility = journey.get("public_visibility") or {}
            evidence = journey.get("source_evidence") or []

            if visibility.get("approved_for_public_disclosure") is not True:
                omitted_claims.append({
                    "journey_id": jid,
                    "reason": "not_approved_for_public_disclosure",
                })
                continue
            if not evidence:
                omitted_claims.append({
                    "journey_id": jid,
                    "reason": "missing_source_evidence",
                })
                continue
            if status != "supported":
                omitted_claims.append({
                    "journey_id": jid,
                    "status": status,
                    "reason": f"journey_status_{status}_not_exposed_as_poppy_api",
                })
                continue

            for iface in journey.get("interfaces") or []:
                kind = iface.get("kind")
                url = iface.get("url")
                if kind not in POPPY_API_TYPES:
                    omitted_claims.append({
                        "journey_id": jid,
                        "interface_kind": kind,
                        "reason": (
                            "non_api_channel_omitted_from_poppy_apis_to_avoid_inventing_routes_or_fields"
                        ),
                    })
                    continue

                source_action_ids = iface.get("source_action_ids")
                if not isinstance(source_action_ids, list) or not source_action_ids:
                    omitted_claims.append({
                        "journey_id": jid,
                        "interface_kind": kind,
                        "reason": "missing_interface_source_evidence",
                    })
                    continue

                if type(iface.get("auth_active")) is not bool:
                    omitted_claims.append({
                        "journey_id": jid,
                        "interface_kind": kind,
                        "reason": "invalid_auth_active_boolean",
                    })
                    continue

                canon_url, url_reason = normalize_public_url(url or "", allow_tel=False, allow_fragment=False)
                if canon_url is None:
                    omitted_claims.append({
                        "journey_id": jid,
                        "interface_kind": kind,
                        "reason": f"rejected_api_url:{url_reason}",
                    })
                    continue

                api_type = POPPY_API_TYPES[kind]
                key = (api_type, canon_url)
                entry = api_index.get(key)
                if entry is None:
                    entry = {
                        "type": api_type,
                        "url": canon_url,
                        "descriptions": [],
                        "journeys": [],
                        "evidence_ids": [],
                        "auth_active": iface["auth_active"],
                        "auth_mechanism": iface.get("auth_mechanism", "none"),
                    }
                    api_index[key] = entry
                desc = (iface.get("description") or "").strip()
                if desc and desc not in entry["descriptions"]:
                    entry["descriptions"].append(desc)
                if jid not in entry["journeys"]:
                    entry["journeys"].append(jid)
                for ev in evidence:
                    eid = ev.get("evidence_id")
                    if eid and eid not in entry["evidence_ids"]:
                        entry["evidence_ids"].append(eid)

        document: dict[str, Any] = {
            "protocol_version": POPPY_VERSION,
            "organization": {
                "name": merchant_name.strip(),
                "domain": domain,
            },
        }
        field_mappings.append({
            "source_field": "merchant.name",
            "target_field": "organization.name",
        })
        field_mappings.append({
            "source_field": "merchant.origin",
            "target_field": "organization.domain",
        })

        apis: list[dict[str, str]] = []
        for idx, key in enumerate(sorted(api_index)):
            entry = api_index[key]
            joined_journeys = ", ".join(entry["journeys"])
            description = entry["descriptions"][0] if entry["descriptions"] else (
                f"Supported journeys ({joined_journeys}) for {merchant_name.strip()}."
            )
            # Never emit auth/OAuth fields into poppy.json (OAuth metadata uses RFC 8414/9728;
            # never mark inactive auth as active and never invent Poppy fields).
            apis.append({
                "type": entry["type"],
                "url": entry["url"],
                "description": description,
            })
            field_mappings.append({
                "source_journeys": entry["journeys"],
                "source_evidence_ids": entry["evidence_ids"],
                "target_field": f"apis[{idx}]",
                "api_type": entry["type"],
                "url": entry["url"],
                "auth_active_in_profile": entry["auth_active"],
                "auth_mechanism_in_profile": entry["auth_mechanism"],
                "note": "Poppy 1.0 discovery entry; auth metadata is not fabricated in poppy.json.",
            })

        if apis:
            document["apis"] = apis
            status = "draft_generated"
        else:
            status = "minimal_draft_no_api_or_mcp"

        validation_errors = self.validate_output(document)
        if validation_errors:
            refusal_reasons.extend(validation_errors)
            reconciliation = reconcile_with_act_desk(
                None, public_profile, desk_poppy, desk_discovery=desk_discovery
            )
            return AdapterResult(
                adapter_name=self.name,
                protocol_version=self.protocol_version,
                output_filename=self.output_filename,
                status="refused",
                document=None,
                reconciliation=reconciliation,
                field_mappings=field_mappings,
                omitted_claims=omitted_claims,
                refusal_reasons=refusal_reasons,
                auto_published=False,
            )

        reconciliation = reconcile_with_act_desk(
            document, public_profile, desk_poppy, desk_discovery=desk_discovery
        )
        return AdapterResult(
            adapter_name=self.name,
            protocol_version=self.protocol_version,
            output_filename=self.output_filename,
            status=status,
            document=document,
            reconciliation=reconciliation,
            field_mappings=field_mappings,
            omitted_claims=omitted_claims,
            refusal_reasons=refusal_reasons,
            auto_published=False,
        )

    def validate_output(self, document: dict[str, Any]) -> list[str]:
        """Validate strict ACT desk Poppy 1.0 subset output (zero invented fields or unsafe content)."""
        errors: list[str] = []
        if not isinstance(document, dict):
            return ["poppy document must be a JSON object"]

        extra_top = sorted(set(document) - ALLOWED_TOP_LEVEL_KEYS)
        if extra_top:
            errors.append(f"unexpected top-level Poppy fields: {', '.join(extra_top)}")
        if document.get("protocol_version") != POPPY_VERSION:
            errors.append(f"protocol_version must be {POPPY_VERSION!r}")

        org = document.get("organization")
        if not isinstance(org, dict):
            errors.append("organization must be an object")
        else:
            extra_org = sorted(set(org) - ALLOWED_ORG_KEYS)
            if extra_org:
                errors.append(f"unexpected organization fields: {', '.join(extra_org)}")
            name = org.get("name")
            if not isinstance(name, str) or not name.strip():
                errors.append("organization.name must be a non-empty string")
            else:
                if find_text_secrets(name) or find_disallowed_emails(name) or find_unsafe_embedded_urls(name):
                    errors.append("organization.name contains unsafe URL, secret, or disallowed email")
            domain = org.get("domain")
            if not isinstance(domain, str) or not domain.strip():
                errors.append("organization.domain must be a non-empty string")
            else:
                _, norm_domain, err = normalize_public_origin(f"https://{domain}")
                if err or norm_domain != domain:
                    errors.append(f"organization.domain is not a valid normalized public domain: {domain!r}")

        if "apis" in document:
            apis = document["apis"]
            if not isinstance(apis, list) or not apis:
                errors.append("apis must be omitted when empty, or be a non-empty array")
            else:
                for idx, entry in enumerate(apis):
                    if not isinstance(entry, dict):
                        errors.append(f"apis[{idx}] must be an object")
                        continue
                    extra_api = sorted(set(entry) - ALLOWED_API_KEYS)
                    if extra_api:
                        errors.append(f"apis[{idx}] has unexpected fields: {', '.join(extra_api)}")
                    if entry.get("type") not in ALLOWED_API_TYPE_VALUES:
                        errors.append(f"apis[{idx}].type must be one of {sorted(ALLOWED_API_TYPE_VALUES)}")
                    ok, reason = validate_public_url(entry.get("url", ""), allow_tel=False, allow_fragment=False)
                    if not ok:
                        errors.append(f"apis[{idx}].url rejected: {reason}")
                    desc = entry.get("description")
                    if not isinstance(desc, str) or not desc.strip():
                        errors.append(f"apis[{idx}].description must be a non-empty string")
                    elif find_text_secrets(desc) or find_disallowed_emails(desc) or find_unsafe_embedded_urls(desc):
                        errors.append(f"apis[{idx}].description contains unsafe URL, secret, or disallowed email")
        return errors
