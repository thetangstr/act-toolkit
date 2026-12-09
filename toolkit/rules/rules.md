# The nine rules

These are the only things the kit insists on. Everything else is yours to
decide. The rules never override what the business has already promised
its customers. Where a rule and the business's own policy seem to disagree,
keep the policy, and record the disagreement as a gap for the maintainer. Each rule says what must be true, why, and how it usually gets broken.

"Customer" is the person the assistant acts for. "Business" is the
application being connected. "Assistant" is the customer's AI assistant.

The rules apply to the path the assistant uses. Where that path shares code
with the business's own website or app, such as payment confirmation, fix a
broken rule in the shared code so every customer benefits, and say which
existing behaviour changed. Weaknesses that exist only on the website's own
path are listed for the maintainer, not silently fixed or ignored.

## R1 Concrete terms

Before any commitment, the customer sees the merchant, the exact item,
the quantity, the total including tax and fees, and the terms that apply.

**Why.** An approval is only worth what the customer knew when they gave it.
An assistant's summary is not the business's offer.

**Common ways it is broken**

- The total shown excludes tax or fees that are added later.
- The assistant paraphrases the terms; the business never states them.
- A limit the customer gave ("under $75") is judged by the assistant from
  list prices, not checked by the business against the final total.

## R2 Bound approval

Approval applies to one version of the terms. If the price, item, quantity,
place or conditions change, or the terms expire, the old approval cannot
commit anything.

The terms are checked twice: when the customer approves, and again when the
business verifies the payment.

Which moment counts for expiry is the business's decision, not this kit's.
The usual choice is the time the provider says the customer paid: a customer
who paid in time has met the terms, however late the business hears about
it. Find what the business does today and keep it. If its policy and its
code are silent, record the gap `terms-staleness-undefined`; do not pick.
Whichever it is, a payment made in time is never both kept and refused, and
a notice that arrives late is not, for that reason alone, grounds to refuse
a payment the provider shows was made in time.

**Why.** Time passes between seeing an offer and paying for it. Stock sells,
prices change, the customer asks for a variation.

**Common ways it is broken**

- The payment is created from the current price, not the price approved.
- Terms have no expiry, so an approval from last week still works.
- A change request ("make them blue") reuses the earlier approval.

## R3 A human approves

Approval happens somewhere the assistant cannot act for the customer. The
assistant saying "approved" commits nothing.

The human step must require something the assistant does not hold: the
customer's own sign-in, proved by something only they have or know. The
credential the business gives the assistant must be refused there. Assume
the assistant may have a browser and may be handed the approval link; a link
alone, or a fact the assistant already knows such as the customer's email,
must not be enough to approve.

**Why.** The assistant is the party asking for the action. It cannot also be
the proof that the customer agreed.

**Common ways it is broken**

- An operation takes an `approved: true` argument.
- The approval step can be completed by any caller who has the link's
  contents, with no action by a person.
- The human step exists but does not show the terms being approved.
- The human step accepts the same credential the assistant was given.
- Signing in needs only something the assistant knows, such as an email.

## R4 Identity comes from sign-in

Who the customer is, and which business or account they are dealing with,
comes from an authenticated session. It never comes from what the assistant
passes in.

When the business grants an assistant access on a customer's behalf, that
grant: is given by the customer from behind their existing sign-in; is a
separate credential from the customer's own session; is limited to this
workflow; expires and can be withdrawn; and is never, by itself, approval to
buy anything.

Record which grant each request came through. When a grant is withdrawn,
whatever that assistant left waiting for the customer's approval can no
longer be approved; the customer starts it again if they still want it.
Whether the same applies when a grant simply expires is the business's
decision. Either way, things already approved and committed are untouched.

**Why.** Anything in an argument can be invented, mistaken or injected by
content the assistant read.

**Common ways it is broken**

- Operations accept a customer, account or tenant identifier as input.
- A lookup by order number alone returns the order to whoever asks.
- Connecting an account is treated as approval to purchase.

## R5 The system of record confirms

An outcome is reported only when the business's own system says so, after
that system has verified payment itself. Where the action involves no
payment (a free trial, a cancellation), the first half still applies in
full: the business's own system says so, and nothing else does.

Verifying a payment means all of: the notice really came from the provider;
it has not been applied before; it is for this order; and the amount equals
what the customer approved. A genuine notice can be late, because providers
retry for hours. Protect against a notice being replayed by recognising
it, not by refusing notices older than some age. A payment that fails either of the last two is never accepted
for this order. If it was taken against this order, such as one for the
wrong amount, it is refunded. If it belongs to a different order, it stays
with that order: it is not applied here and not refunded on this order's
account.

**Why.** The customer will rely on the answer. Only the system that fulfils
the order can say it was accepted.

**Common ways it is broken**

- Arriving at a "success" return address marks the order paid.
- A payment notification is trusted without verifying who sent it.
- The assistant reports success from the reply to its own request, and
  nothing reads the business's state back.

## R6 Replays are safe

Retries, duplicate provider notifications and restarts never create a second
payment, order or receipt. When the business cannot tell what happened, the
state is pending, and nothing is retried blind. Pending has a limit: the
business states how long it may last and what happens then.

**Why.** Networks drop replies, providers deliver notifications more than
once, and assistants retry.

**Common ways it is broken**

- A retried request creates a second order because nothing identifies it as
  the same operation.
- The same notification processed twice issues two receipts.
- The same operation key is accepted with different contents.
- A timeout is treated as failure and the customer is charged again.

## R7 Paid but not accepted is handled

If the business cannot accept after payment has been taken, the customer is
refunded and told why.

This must not depend on the provider's patience. If the business was down
when the payment was taken and the provider has stopped retrying its notice,
the business still finds the payment, by asking the provider, and accepts or
refunds it. "Told why" means at least that the reason is in the status the
customer reads; a message to the customer is better.

Whether the business can ask depends on the provider. Before taking money,
make sure the payment can be found afterwards without relying on the reply
to the request that started it: give the provider the business's own
reference for the order, and confirm the provider can return a payment by
that reference. If it cannot, record the gap `payment-not-findable`. The
rule then cannot be met by the business's code alone: the plan must name
who checks with the provider by hand, and how soon. A customer is never
left charged while their order stays pending without a limit.

**Why.** Payment and acceptance are different events. Stock can run out and
terms can expire between them.

**Common ways it is broken**

- The last item is sold twice and the second buyer has paid for nothing.
- A payment that lands after the terms expired is silently kept.
- The refund exists as a manual process nobody triggers.
- A payment taken during an outage is never noticed once the provider stops
  retrying.
- The only record of which payment belongs to the order is the reply that
  was lost, so the order stays pending and the money stays taken.

## R8 Recoverable and private

The same customer can read the same outcome in a later session. Nobody else
can.

**Why.** The first conversation ends. The customer comes back to ask where
their order is, and must get the business's answer, not the assistant's
memory.

**Common ways it is broken**

- The outcome lives only in the conversation that created it.
- Recovery depends on a reference the customer has to remember and paste.
- Any signed-in customer can read any order by guessing its reference.

## R9 Honest labels

Reports say what was actually done. Simulated is called simulated. A review
of a host's published rules is not called an observed test.

**Why.** The people relying on the report cannot see how the evidence was
produced.

**Common ways it is broken**

- "Tested with payments" when the payment provider was a stand-in.
- "Works with" a host that was only read about.
- "Listed" used to mean "submitted".
