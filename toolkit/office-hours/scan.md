# Scan the business

Use [the inventory schema](schemas/inventory.schema.json). Record the
commit you read, or the API documentation URL and date, in `read_at`.
The scan is a read of the supplied material.

## Code

1. List the route table, form handlers, API handlers, scheduled jobs and
   staff screens before following any entry point. Include integration
   callbacks and hosted links.
2. Follow each entry point to the records it reads and changes and to any
   call that takes or returns money. In `changes`, record what the action
   is for. Put any incidental writes by a read in `read_side_effects`
   with `change` and `where` citations for each. A booking-list page
   might expire holds before displaying them. Record the expiry and
   stock release as side effects and ask what a lapsed hold should show.
3. Trace how sign-in checks the customer's secret, where sessions live,
   what they can reach, and the stable customer ID. Find how the identifier
   is normalized at registration, stored, and looked up at sign-in. Record
   casing, collation and whitespace evidence and confirm the rules in
   OH-27. Use OH-05 for proof of identity.
4. Read the business's policies and help. Cite each rule and the line
   that enforces it. Record a question when the behavior is unclear.
5. Write one action for each thing a person can do in the business's own
   words. Combine the form, submit and result routes of one action, and
   include all their citations. Identify staff actions and system effects
   separately where the same route has different authority or effects.

Use repository-relative `path:line` references in `where`, with a positive
line number. Trace assertions about the affected records, reversibility
and authority to a citation. Turn any proposed row without a citation
into a question. Keep `reads` and `changes` specific enough to decide the
mark. A row that moves money names the records or financial state it changes.
Use `confidence: read` for behavior you saw in code.

## Existing surfaces

Record how each action is reached today. The strongest reusable interface
is one that carries the customer's authority and returns the business's
own result.

- **Provider integration.** Check whether it covers the required read and
  write on this plan and region, takes the customer's authority and has a
  test mode and a real confirmation.
- **Documented API.** Look for scoped sign-in, a stable result lookup, safe
  retries and a test mode. Record any extra fees or different behavior for
  OH-25.
- **Maintainer's service.** Find pricing, payment, confirmation and
  read-back functions. Reuse the business's authorization and policy checks.
- **Hosted link.** A customer can complete the step there. With an
  authorized result lookup, report the outcome from that read. With a link
  alone, report the hand-off.

Use `page`, `api`, `staff only`, `provider integration` and `hosted link`
as the inventory's `reached_today` values. Continue with code beside
the business's own handlers when the business can add and enforce the
private routes. Use the `platform-owned` stopper when the business
cannot change those routes and the required platform interface is closed
to this account, requires driving a human screen, or is forbidden by policy.

For documentation alone, follow [docs-only.md](docs-only.md).
