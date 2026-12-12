"""Poppy 1.0 draft exporter and ACT desk reconciliation (stdlib only).

Matches Poppy 1.0 discovery metadata (personalagentprotocol.org/docs/1.0/spec,
section 3) and reconciles cleanly with ACT desk's GET /.well-known/poppy.json
route without ever inventing fields, marking inactive auth as active, or
auto-publishing.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit

from . import AdapterResult

POPPY_VERSION = "1.0"
POPPY_API_TYPES = {"existing_mcp": "mcp", "existing_api": "rest"}
ALLOWED_TOP_LEVEL_KEYS = frozenset({"protocol_version", "organization", "apis"})
ALLOWED_ORG_KEYS = frozenset({"name", "domain"})
ALLOWED_API_KEYS = frozenset({"type", "url", "description"})
ALLOWED_API_TYPE_VALUES = frozenset({"mcp", "rest"})

PRIVATE_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
PRIVATE_PATH_SEGMENTS = frozenset({
    "admin", "internal", "private", "staff", "backoffice", "debug", "agent-bridge",
})
CREDENTIAL_QUERY_KEYS = frozenset({
    "token", "api_key", "apikey", "secret", "key", "signature", "password", "auth", "access_token",
})


def normalize_public_origin(origin: str) -> tuple[str | None, str | None, str | None]:
    """Validate and normalize an https:// origin -> (normalized_origin, domain, error)."""
    if not isinstance(origin, str) or not origin.strip() or re.search(r"\s", origin):
        return None, None, "origin must be a non-empty https:// URL without whitespace"
    parts = urlsplit(origin)
    if parts.scheme.lower() != "https":
        return None, None, "public Poppy origin must use https://"
    if parts.username or parts.password:
        return None, None, "origin must not contain userinfo"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None, None, "origin must not include a path, query, or fragment"
    host = (parts.hostname or "").lower()
    if not host:
        return None, None, "origin must include a hostname"
    if _is_private_or_local_host(host):
        return None, None, "origin must not use loopback, private IP, or internal hostname"
    try:
        port = parts.port
    except ValueError:
        return None, None, "origin port is invalid"
    domain = host if port in (None, 443) else f"{host}:{port}"
    return f"https://{domain}", domain, None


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


def _is_safe_public_api_url(url: str) -> tuple[bool, str]:
    if not isinstance(url, str) or not url.strip() or re.search(r"\s", url):
        return False, "invalid_or_blank_url"
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        return False, "non_https_url"
    if parts.username or parts.password:
        return False, "url_contains_userinfo"
    host = (parts.hostname or "").lower()
    if not host or _is_private_or_local_host(host):
        return False, "private_or_local_host"
    segments = [seg.lower() for seg in parts.path.split("/") if seg]
    if any(seg in PRIVATE_PATH_SEGMENTS for seg in segments):
        return False, "private_or_admin_path"
    if parts.query:
        for pair in parts.query.split("&"):
            key = pair.split("=", 1)[0].strip().lower()
            if key in CREDENTIAL_QUERY_KEYS:
                return False, "credential_query_param"
    return True, "ok"


def _domain_from_url(url: str | None) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("https", "http") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() == "https" and port in (None, 443):
        return host
    if parts.scheme.lower() == "http" and port in (None, 80):
        return host
    return f"{host}:{port}"


def reconcile_with_act_desk(
    draft: dict[str, Any] | None,
    public_profile: dict[str, Any],
    desk_poppy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile a Poppy 1.0 draft with ACT desk's /.well-known/poppy.json route."""
    merchant = public_profile.get("merchant") or {}
    discovery = merchant.get("desk_discovery") or {}
    draft_origin = merchant.get("origin")
    draft_domain = _domain_from_url(draft_origin)

    has_desk = bool(discovery.get("has_act_desk")) or desk_poppy is not None
    bridge_open = list(discovery.get("bridge_open_blocking") or [])

    if not has_desk:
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

    desk_origin = discovery.get("desk_origin")
    desk_mcp_url = discovery.get("desk_mcp_url")
    desk_domain = _domain_from_url(desk_origin)
    desk_name = None
    desk_apis: list[tuple[str, str]] = []

    if desk_poppy is not None:
        org = desk_poppy.get("organization") or {}
        if isinstance(org.get("domain"), str) and org["domain"].strip():
            desk_domain = org["domain"].strip().lower().removesuffix(":443")
            desk_origin = desk_origin or f"https://{desk_domain}"
        if isinstance(org.get("name"), str) and org["name"].strip():
            desk_name = org["name"].strip()
        for entry in desk_poppy.get("apis") or []:
            if isinstance(entry, dict) and isinstance(entry.get("type"), str) and isinstance(entry.get("url"), str):
                desk_apis.append((entry["type"], entry["url"]))
                if entry["type"] == "mcp" and not desk_mcp_url:
                    desk_mcp_url = entry["url"]
    elif desk_mcp_url:
        desk_apis.append(("mcp", desk_mcp_url))
    elif desk_origin:
        desk_apis.append(("mcp", desk_origin.rstrip("/") + "/mcp"))

    conflicts: list[dict[str, Any]] = []
    if bridge_open:
        conflicts.append({
            "code": "bridge_has_open_blocking",
            "detail": f"bridge.json still has unresolved blocking decisions: {', '.join(bridge_open)}",
        })

    if draft is None:
        return {
            "status": "conflict_requires_owner_resolution" if conflicts else "reconciled_with_act_desk",
            "desk_origin": desk_origin,
            "draft_origin": draft_origin,
            "conflicts": conflicts,
            "guidance": (
                "No Poppy draft emitted; keep ACT desk's /.well-known/poppy.json as the single source "
                "after resolving any blocking decisions."
            ),
        }

    draft_apis = [
        (entry["type"], entry["url"])
        for entry in (draft.get("apis") or [])
        if isinstance(entry, dict) and isinstance(entry.get("type"), str) and isinstance(entry.get("url"), str)
    ]

    same_origin = bool(desk_domain and draft_domain and desk_domain == draft_domain)
    if same_origin:
        if desk_name and desk_name != draft["organization"]["name"]:
            conflicts.append({
                "code": "organization_name_mismatch",
                "detail": (
                    f"ACT desk serves organization.name={desk_name!r} on {desk_domain}, "
                    f"while draft has {draft['organization']['name']!r}."
                ),
            })
        if sorted(set(desk_apis)) != sorted(set(draft_apis)):
            conflicts.append({
                "code": "same_origin_apis_mismatch",
                "detail": (
                    f"ACT desk /.well-known/poppy.json on {desk_domain} advertises {sorted(set(desk_apis))}, "
                    f"while draft would advertise {sorted(set(draft_apis))}."
                ),
            })

    if conflicts:
        return {
            "status": "conflict_requires_owner_resolution",
            "desk_origin": desk_origin,
            "draft_origin": draft_origin,
            "conflicts": conflicts,
            "guidance": (
                "Owner must reconcile the single /.well-known/poppy.json served on this origin "
                "(or host ACT desk on a dedicated subdomain) before publishing."
            ),
        }

    if same_origin:
        guidance = (
            f"Draft matches ACT desk's /.well-known/poppy.json on {draft_domain}. "
            "Serve only one authoritative /.well-known/poppy.json on that origin."
        )
    else:
        guidance = (
            f"ACT desk runs on a separate origin ({desk_origin or 'unassigned'}) from the main site "
            f"({draft_origin}). Both origins may serve non-overlapping /.well-known/poppy.json files "
            "after owner review."
        )

    return {
        "status": "reconciled_with_act_desk",
        "desk_origin": desk_origin,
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

        normalized_origin, domain, origin_err = normalize_public_origin(merchant.get("origin", ""))
        if origin_err or not normalized_origin or not domain:
            refusal_reasons.append(f"invalid_serving_origin: {origin_err}")

        journeys = public_profile.get("journeys")
        if not isinstance(journeys, list) or not journeys:
            refusal_reasons.append("no_publicly_approved_journeys")

        if refusal_reasons:
            reconciliation = reconcile_with_act_desk(None, public_profile, desk_poppy)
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

                ok, url_reason = _is_safe_public_api_url(url or "")
                if not ok:
                    omitted_claims.append({
                        "journey_id": jid,
                        "interface_kind": kind,
                        "reason": f"rejected_api_url:{url_reason}",
                    })
                    continue

                api_type = POPPY_API_TYPES[kind]
                key = (api_type, url)
                entry = api_index.get(key)
                if entry is None:
                    entry = {
                        "type": api_type,
                        "url": url,
                        "descriptions": [],
                        "journeys": [],
                        "evidence_ids": [],
                        "auth_active": bool(iface.get("auth_active")),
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
            reconciliation = reconcile_with_act_desk(None, public_profile, desk_poppy)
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

        reconciliation = reconcile_with_act_desk(document, public_profile, desk_poppy)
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
        """Validate strict Poppy 1.0 section 3 output (zero invented fields)."""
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
                    ok, reason = _is_safe_public_api_url(entry.get("url", ""))
                    if not ok:
                        errors.append(f"apis[{idx}].url rejected: {reason}")
                    desc = entry.get("description")
                    if not isinstance(desc, str) or not desc.strip():
                        errors.append(f"apis[{idx}].description must be a non-empty string")
        return errors
