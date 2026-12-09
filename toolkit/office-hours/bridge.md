# Write the bridge spec

The [bridge schema](schemas/bridge.schema.json) describes the front-door
configuration. Use the [Bench Fittings spec](../front-door/stub-business/bridge.json)
as a working example. It has a fixed account call and one customer-scoped
booking read.

1. Copy the display name and test-business flag. Select `in_app` alongside
   the business handlers or `adapter` for a documented interface. From
   OH-05, OH-06 and OH-27, set the methods, identifier kind and label, and
   whether the connection can make accounts. Keep the confirmed casing,
   whitespace, collation and lookup behavior in the relevant call notes.
   The front door rejects whitespace and control characters in a submitted
   identifier, NFKC-normalises it and lower-cases it. Case-sensitive
   identifier matching is incompatible with password sign-in here.
2. Always include `account`. For `password` include `verify_password`.
   For `email_code` include `deliver_code` and `resolve_customer`. Use
   `exists` for a private route already served and `to_add` for work still
   needed. Cite the code or documentation the builder should reuse. The
   fixed routes are defined by the
   [business bridge contract](../front-door/bridge-contract.md).
3. Add up to six additional reads, each citing its `open_read` action IDs
   in `from_actions`. Give each a unique lowercase operation name with
   underscores as needed. The front door reserves `get_capabilities` and
   `get_my_account`. Use `/agent-bridge/customers/{customer_id}/<read>`.
   The final path segment is the call the bridge advertises from
   `/agent-bridge/version`. Each operation is signed-in and takes no inputs.
   When a source read has `read_side_effects`, write at least two entries
   in the operation's `requirements` array. Say which writes the bridge
   read must skip and how stale state should appear. Use the stakeholder's
   answer to OH-28 or a scan question with that action in `stale_state_for`.
   A bookings list can say
   “Leave holds and stock unchanged during this read” and “Report a
   lapsed hold as ended.” The builder and reviewer use these requirements.
4. Set `open_operation` from OH-07 and the per-minute `limits` from OH-15
   within 30 to 120. Write OH-14's revocation events under
   `withdrawal.revoke_on`. List each `needs_approval` action in
   `not_built`. Keep the tool-derived `open_blocking` array. Validation
   and front-door startup stop while a blocking decision is pending or open.
   Run `oh.py queue` again after editing the map to refresh the bridge's
   blockers for effectful reads.
5. Use customer-facing language in titles and descriptions. Example
   addresses may use an email domain ending in `.test` or `example.com`.
   Titles, descriptions and notes may not contain street addresses.

Carry OH-29's restart requirements and OH-30's proxy and limit address
choice into the deployment handoff. Confirm these against behavior before
customers connect. The current front door persists issued grants, restarts
pending approvals, and keys unsigned MCP limits on the socket peer.

The business builder adds each `to_add` route in the business's language,
beside the code in `existing_code`, and reuses its checks. Require the
bridge secret on every route, bind the bench bridge to loopback, and
return the response shapes in the bridge contract. The contract test
checks the routes, unauthorized responses and isolation between two
synthetic customers. Set `BRIDGE_URL` to the loopback URL, `BRIDGE_SECRET`
in the environment, and `CUSTOMERS_FILE` to the mode-600 file described
in the bridge contract, stored outside the repository.

```sh
python3 agents-welcomed/front-door/bridge-contract-test.py "$BRIDGE_URL" \
  --secret-env BRIDGE_SECRET --customers-file "$CUSTOMERS_FILE" \
  --spec agent-access/bridge.json
```
