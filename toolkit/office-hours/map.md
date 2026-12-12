# Write the enablement map

Use [the map schema](schemas/map.schema.json). Carry the approved
intent and assistant list across from the interview. Pick the first
workflow with OH-23 and record its inventory ID and why it comes first.

| Mark | Meaning |
| --- | --- |
| `open_read` | The assistant may read for the signed-in customer without approval for each read. Use for that customer's authorized records after a stakeholder approves the specific action. The bridge read performs no writes or money movement. |
| `needs_approval` | The assistant may prepare the action. The customer approves on a human step. Record it for later work. |
| `hand_off` | Say where the customer should go and report “handed off”. |
| `not_offered` | Tell the customer the action is unavailable through the assistant. |

Give each inventory action exactly one mark, a reason and the IDs of the
decided questions that produced it. Match the recorded per-action marks
from OH-08, OH-09 and OH-10. Resolve disagreements with the stakeholder
before exposing a read or preparing an action for approval. Use `scan`
where the inventory supports a hand-off or omission. Name the scope
in the reason or `who`. Put any address or other input handling in
`notes` where OH-26 affects the action.

Use `hand_off` for public information the customer can find on an
existing site and name the destination. The single optional public
capabilities description is configured separately through OH-07.
Use `hand_off` for staff actions the customer can request through
an existing channel. Use `not_offered` for staff actions without a
customer route and for internal callbacks or scheduled jobs.

A read with empty `changes` and a cited `read_side_effects` list can
ship as `open_read` once OH-28 or a scan question with that action in
`stale_state_for` has a stakeholder answer and the bridge requirements
cover both omitted writes and stale state. Use `hand_off` to send the
customer to the site while the decision is open.

List every open decision in `open_decisions`. For each open blocking
decision, write a gap, its originating decision ID and what the gap stops.
Use existing gap names where they fit.

- `platform-owned`
- `nowhere-to-serve`
- `no-delegated-sign-in`
- `no-test-customers`
- `no-staging-copy`

Existing interview gaps remain available for later work:
`workflow-undefined`, `outcome-undefined`, `no-system-of-record`,
`authority-undefined`, `terms-staleness-undefined`, `sign-in-proves-nothing`,
`payment-confirmation-undefined`, `cancellation-policy-missing`,
`refund-policy-missing`, `replay-handling-undefined`,
`paid-not-accepted-undefined`, and `hosts-undefined`. Name any uncovered gap
and say which work must wait for an answer.

Once the map is validated, you can build and export a verified merchant
capability profile and Poppy 1.0 draft directly from `inventory.json`,
`decisions.json`, `map.json`, and optional `bridge.json` using
[capability-profile.md](capability-profile.md).
