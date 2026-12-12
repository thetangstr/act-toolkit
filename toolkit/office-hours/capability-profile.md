# Verified merchant capability profile and Poppy 1.0 draft adapter

This document specifies how Component 1 (Survey and Office Hours) produces a
verified, protocol-neutral merchant capability profile, protocol-free public
artifacts, and a validated Poppy 1.0 draft from the existing 0.6 contracts.

## 1. Why and how it extends Component 1

Office hours already produces `inventory.json`, `decisions.json`, `map.json`,
and an optional `bridge.json`. Many independent merchants never install ACT's
booking desk or stop on an office-hours stop path (such as public information
only, a platform-owned system, or an existing API/MCP surface).

This extension reuses those existing Component 1 files directly:

- **No second interview.** Actions, citations, stakeholder marks, and open
  blockers come from `inventory.json`, `decisions.json`, `map.json`, and
  optional `bridge.json`.
- **No desk rebuild.** Works identically for merchants that never install ACT's
  desk, and reconciles cleanly when an ACT desk is present.
- **Explicit separate disclosure approval.** A lightweight
  `disclosure-approvals.json` file records the merchant's `https://` serving
  origin, observed public links/terms, optional ACT desk discovery details, and
  a separate per-capability `approved_for_public_disclosure` sign-off. Without
  it, public export fails closed.
- **Strict separation of declaration vs. runtime proof.** Every generated
  profile carries `artifact_guarantee: "spec_valid_declaration_only_not_runtime_proof"`.
  Internal profiles carry `artifact_sensitivity: "internal_restricted_do_not_publish"`
  (with secrets and unsafe routes redacted before persisting); public exports
  carry `artifact_sensitivity: "public_approved_projection"` and strip internal
  desk discovery metadata and raw decision notes. A spec-valid profile or Poppy
  draft is discovery/declaration metadata only; it is never proof that any
  assistant discovered it or completed a transaction.
- **No stale cached overrides.** `oh.py export-profile` always rebuilds from the
  current validated Component 1 inputs and disclosure approvals. When
  `--profile` is supplied, exact canonical agreement with the freshly built
  profile is required so revoked approvals or tampered fields always fail closed.

## 2. Versioned, protocol-neutral capability profile (`schema_version: "1.0"`)

Schema: [capability-profile.schema.json](schemas/capability-profile.schema.json).

Each profile describes `merchant` (`name`, exact `https://` `origin`,
`source_mode`, `read_at`, optional `contact` and `desk_discovery`),
`source_inputs` (SHA-256 digests of the consumed Component 1 files), and an
ordered list of `journeys` (`book`, `change`, `cancel`, extensible to other
lowercase journey IDs).

Each journey strictly separates four concerns:

1. **Support status (`status`):**
   - `supported` — evidenced customer-facing web, API, or MCP interface exists
     and is permitted.
   - `unsupported` — confirmed not offered or unavailable.
   - `unknown` — evidence is incomplete or governing decisions remain open.
   - `intentional_human_handoff` — deliberately routed to staff (phone, contact
     page, or in-person desk), not broken and not fabricated as automated.
2. **Real interfaces (`interfaces[]`):**
   - Allowed kinds: `signed_out_web`, `authenticated_web`, `existing_api`,
     `existing_mcp`, `staff_handoff`.
   - Never invent a route, never emit an `/agent-bridge` or `/admin` or
     `/internal` path, and never expose non-`https://`, loopback, or RFC1918
     URLs publicly.
   - `auth_active` is `false` unless real active authentication/OAuth is
     actually configured and evidenced.
3. **Customer requirements (`requirements`):**
   - `inputs`: required customer fields.
   - `material_terms`: `price`, `tax_and_fees`, `deposit`,
     `cancellation_change_policy`, and `waivers_and_eligibility` (explicitly
     `"unknown"` when unconfirmed, never silently omitted).
   - `identity`: whether sign-in or contact details are required.
   - `consent_write_approval`: whether human write approval is required and how.
     A `needs_approval` map mark or a writing action always requires it.
   - `staff_fallback`: available human channel, target, and notes. The target
     must be the approved merchant contact or a grounded interface.
4. **Evidence, verification level, and disclosure approval:**
   - `source_evidence[]`: concrete citations, IDs, and SHA-256 source digests
     linking back to `inventory.json`, `decisions.json`, `map.json`,
     `bridge.json`, `survey/findings.jsonl`, or inspected public URLs. The
     public projection keeps only record IDs, digests and fixed-template
     summaries; raw evidence text and locations stay in the internal profile.
   - `verification_level`: strictly distinct `declared`, `observed`, or
     `independently_completed`. Component 1 rejects self-asserted
     `independently_completed` in `build-profile`, `validate-profile`, and
     `export-profile` unless bound to a validated external
     `verification-result.json` (`evaluator.mode: "independent_runtime_eval"`,
     matching `capability_profile_digest`, `completed >= 1`, and attributable
     `authoritative_readback` with non-null `system_of_record` and
     `evidence_ref`).
   - `public_visibility`: separate per-journey merchant approval
     (`approved_for_public_disclosure`, `approved_by`, `approved_at`, `reason`).
     Export fails closed whenever `source_evidence` is empty or
     `approved_for_public_disclosure` is not `true`.

## 3. Protocol-free generic outputs (no protocol required)

Running `oh.py export-profile` writes deterministic, fail-closed outputs that
are immediately useful even when no assistant supports Poppy or any other
discovery protocol:

1. **`merchant-capability-profile.public.json`** — contains only
   evidence-grounded, publicly approved journeys. Private/admin URLs, non-HTTPS
   URLs, loopback/RFC1918 hosts, secrets/tokens, and unapproved emails are
   stripped or rejected before output.
2. **`agent-instructions.md`** — concise plain-language instructions with real
   links and material terms for `supported` journeys, honest handoff targets
   for `intentional_human_handoff`, and explicit `unsupported` / `unknown`
   notices. It explicitly does **not** assume any assistant auto-discovers a
   bespoke file; merchants can publish or paste it in help pages or developer
   docs.
3. **`export-trace.json`** — auditable before/after trace mapping each input
   file digest, optional consumed `--desk-poppy` digest (`desk_poppy_sha256`),
   and evidence ID to the internal profile, public profile, and Poppy draft.
   Excluded journeys, rejected interfaces, and desk conflicts emit only opaque
   IDs/digests, reason codes, and sanitized field-level summaries — never
   echoing excluded/rejected URLs, private paths, or raw query tokens. The
   entire trace passes final privacy, URL, and secret validation before write.

## 4. Narrow adapter seam and Poppy 1.0 draft exporter

`toolkit/office-hours/adapters/` defines one minimal `ProtocolAdapter` seam
(`export(public_profile, desk_poppy=...) -> AdapterResult` and
`validate_output(document)`), with Poppy 1.0 (`adapters/poppy.py`) as the sole
initial implementation. Additional protocol adapters should be added only when
explicitly requested.

### Poppy 1.0 draft rules (`poppy.draft.json`)

- **Offline subset conformance scope.** The offline adapter conforms strictly to
  this repository's existing ACT desk Poppy 1.0 subset (`desk/actdesk/server.py`,
  matching `protocol_version`, `organization`, and `apis[]` with `type`, `url`,
  and `description`). Without external normative Poppy 1.0 conformance vectors
  in this offline repository, REST entries and organization-only minimal drafts
  are treated as strict subset drafts rather than live-platform certification.
- **Draft only, never auto-published.** Review and publish manually on the
  merchant's serving origin at `/.well-known/poppy.json`.
- **Explicit canonical serving origin required.** Uses the merchant's lowercase
  `https://` origin (dropping default port `:443` and rejecting shorthand/non-public
  IPs, invalid RFC 1035/1123 host labels, and reserved/internal hosts) for
  `organization.domain`. If the serving origin is missing or invalid, draft
  generation is refused cleanly (`draft_generated: false`, no fabricated
  domain, and explicit refusal reason in `export-trace.json`).
- **Per-interface grounding, strict booleans, and no false-active auth.** Emits
  `apis[]` **only** when real, per-interface evidence-grounded, publicly
  approved `existing_mcp` (`type: "mcp"`) or `existing_api` (`type: "rest"`)
  endpoints exist in `inventory.json`, `bridge.json`, or survey findings.
  Each interface must be vouched for by one action that `map.json` permits and
  whose channel fits the interface kind, and a URL declared or observed as a
  web page is never accepted as an API or MCP endpoint.
  Boolean flags require strict JSON booleans, `map.json` restrictions apply
  before requested status, and `auth_active: true` requires matching source
  evidence. Never fabricates an `/mcp` route, never invents `browser`/`web`
  fields, and never marks auth/OAuth as active when ungrounded.
- **Refusal of unsupported claims.**
  - For a browser-only or staff-only merchant with publicly approved journeys
    and a valid explicit serving origin but no real API/MCP endpoint, emits a
    minimal organization-only draft (`protocol_version` + `organization`, no
    `apis`) and records every non-API channel in `export-trace.json` under
    `poppy_adapter.omitted_claims`.
  - If no publicly approved journeys remain or the merchant origin is missing or
    invalid, refuses to emit `poppy.draft.json` (`draft_generated: false`) and
    records exact `refusal_reasons`.
- **ACT desk reconciliation.** Validates consumed `bridge.json` fields and
  checks bridge blockers **before** returning `standalone_no_desk`. A declared
  desk needs its served snapshot (`--desk-poppy`); without one the result is a
  conflict. With a snapshot, validates snapshot shape and URLs, compares configured
  `desk_origin` and `desk_mcp_url` against the snapshot before allowing genuine
  separate-host deployments, and flags unknown or contradictory auth/scope
  metadata for owner review, reporting one of three explicit states:
  - `standalone_no_desk` — merchant does not run an ACT desk and has no open
    bridge blockers.
  - `reconciled_with_act_desk` — draft aligns with the ACT desk's serving
    origin and `/mcp` endpoint (or runs on a separate verified host/subdomain
    whose configured origin and MCP endpoint match the desk snapshot cleanly).
  - `conflict_requires_owner_resolution` — bridge blockers remain open,
    configured desk origin/endpoint contradicts the snapshot, snapshot declares
    unknown/contradictory auth or scopes, snapshot contains invalid/unsafe URLs,
    or same-origin `organization.name` / `apis` disagree. Never silently
    conflicts and never echoes raw unsafe snapshot URLs into traces.

## 5. Attachable runtime result contract (`verification-result.schema.json`)

Schema: [verification-result.schema.json](schemas/verification-result.schema.json).

Runtime evaluation tools remain completely decoupled from Component 1. Any
independent evaluator can later attach a `verification-result.json` referencing
the `capability_profile_digest` and recording, per journey:

- `declared` — snapshot from the capability profile (`status`,
  `verification_level`, `interface_kinds`, `publicly_approved`).
- `actual_named_assistant_step` — exact `assistant_name`, `observation_date`,
  `observation_status` (strictly distinguishing `observed`, `not_observed`, and
  `not_on_site`), `step_reached`, `stopped_reason`, and `raw_counts`
  (`attempts`, `completed`, `reached_final_confirmation`, `blocked`,
  `wrong_terms`, `permission_prompts`).
- `authoritative_outcome` — one of `independently_completed`,
  `reaches_final_confirmation_only`, `blocked`, `unknown`, `wrong_terms`, or
  `unsupported`, paired with `authoritative_readback` (`verified`,
  `system_of_record`, `evidence_ref`).

`oh.py validate-verification` checks this contract offline and rejects invalid
claims such as `independently_completed` without `observed` status, at least
one completed attempt, and `authoritative_readback.verified: true`.

## 6. Current runtime coverage limits and next proof

- **Discovery metadata is not runtime proof.** Publishing `/.well-known/poppy.json`
  does not prove that Muse or any other assistant fetched it, preferred a listed
  endpoint, or completed a transaction.
- **No automatic discovery of bespoke files.** Assistants do not auto-discover
  `merchant-capability-profile.public.json` or `agent-instructions.md`.
- **Unverified browser-agent writes.** Consumer browser agents remain
  unverified for authenticated checkout and write confirmations; keep
  `verification_level` at `declared` or `observed` until an independent
  authoritative readback passes.
- **Next official adapter or browser proof.** Future work (outside this PR)
  can add either a second protocol adapter behind `ProtocolAdapter` when a
  concrete assistant protocol is adopted, or an independent browser-agent
  evaluation harness that emits signed `verification-result.json` records
  against disposable merchant test copies.

## CLI commands

```sh
# 1. Build deterministic internal capability profile from Component 1 files
python3 agents-welcomed/office-hours/oh.py build-profile agent-access

# 2. Validate internal or public capability profile
python3 agents-welcomed/office-hours/oh.py validate-profile agent-access/capability-profile.json
python3 agents-welcomed/office-hours/oh.py validate-profile agent-access/exports/merchant-capability-profile.public.json --public

# 3. Export public profile, plain-language instructions, Poppy 1.0 draft, and audit trace
python3 agents-welcomed/office-hours/oh.py export-profile agent-access --out-dir agent-access/exports

# 4. Validate an attachable runtime verification result offline
python3 agents-welcomed/office-hours/oh.py validate-verification path/to/verification-result.json
```
