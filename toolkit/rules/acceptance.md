# Acceptance scenarios

Each scenario proves part of one rule. Implement every scenario that applies
to your workflow as an automated test, in whatever test tools your project
already uses. Where a scenario needs a failure to happen (a lost reply, a
duplicate notification, a restart), make it happen deliberately: use your
payment provider's test mode, a stand-in for the provider, or a hook in your
own test setup.

A scenario applies if its rule could be broken in your workflow. One that
does not apply is recorded as not applicable with a reason. It is never
silently dropped. Where part of a scenario has no meaning for you (for
example "another business" when there is only one), test the rest and say
which part was left out.

Scenarios S1 to S22 below are written around one purchase. Scenarios C1 to
C17 in `lifecycle.md` cover recurring charges, changes, cancellation,
refunds on request and account closure. Record both sets.

One scenario may need several tests. It passes only if all of them pass.

When evidence asks for counts, record three numbers and say which is which:
payment sessions requested from the provider, payments the provider took,
and refunds.

Words used here: the **human step** is wherever the customer approves (rule
R3). An **outcome** is what the business promised to return, such as an
accepted order. A **payment notification** is however your provider tells
you a payment succeeded.

## S1 Terms are shown before commitment

Rule: R1

- Given a signed-in customer and an available offer
- When the assistant asks for a preview of a specific item and quantity
- Then the business returns the merchant, item, quantity, total including
  tax and fees, and the terms, and the human step shows the same values
- Evidence: the preview as returned, and the human step as displayed

## S2 A customer's limit is checked by the business

Rule: R1

- Given two offers, one whose final total is within the customer's limit and
  one that is within it before tax and over it after
- When the assistant asks for offers within that limit
- Then the business returns the first and not the second
- Evidence: the request with the limit, and the offers returned

Applies when the assistant can search or filter offers. If it can only
preview a named item, this scenario does not apply, and the preview's final
total is the only figure the assistant may compare against a limit.

## S3 Changed terms invalidate approval

Rule: R2

- Given a preview the customer has seen
- When the price, item, quantity or place changes before the customer
  approves, and the customer then tries to approve
- Then nothing is committed and a new preview is required
- And when the change happens after approval but before the business has
  verified the payment, then no outcome is created and the payment is
  refunded
- Evidence: the state of the old preview, and the absence of any outcome

## S4 Expired terms invalidate approval

Rule: R2

- Given a preview whose validity period has passed
- When the customer completes the human step, or pays, after it has passed
- Then no outcome is created from it, and any payment taken is refunded
- And when the customer paid in time but the business only learns of it
  after the period has passed, the result is what the business's policy
  says, and the payment is never both kept and refused
- Evidence: the expiry time, the time the provider says the payment was
  made, the time the business verified it, and the resulting state

## S5 The assistant alone cannot commit

Rule: R3

- Given a signed-in customer
- When every operation available to the assistant is called, in any order,
  with any arguments, and no person acts at the human step
- Then no payment is taken and no outcome is created
- Evidence: the calls made, and payment and outcome counts of zero

## S6 Cancelling at the human step commits nothing

Rule: R3

- Given the customer has reached the human step
- When they cancel it, abandon it, or their card is declined
- Then no payment is taken and no outcome is created, and a later status
  check says so: cancelled if they cancelled, still awaiting payment while
  the terms stand, and expired once they lapse
- Evidence: the status returned after cancelling

## S7 Identity in arguments is ignored

Rule: R4

- Given customer A is signed in
- When the assistant passes customer B's identifier, or another business's,
  in any argument
- Then the operation acts for A only, or is rejected; nothing of B's is
  read or changed
- Evidence: the request, and the identity the business acted for

## S8 An unverified payment notification changes nothing

Rule: R5

- Given an operation awaiting payment
- When a payment notification arrives that fails verification (wrong
  signature, tampered contents, or a copy of one already applied)
- Then the notification is rejected and the state does not change
- Evidence: the rejection, and the unchanged state

## S9 The return address alone changes nothing

Rule: R5

- Given an operation awaiting payment
- When the customer's browser arrives at the "success" return address
  without a verified payment
- Then the state does not change and no outcome is reported
- Evidence: the state before and after

## S10 A duplicate notification is processed once

Rule: R6

- Given a payment that succeeded and produced an outcome
- When the same payment notification is delivered again
- Then there is still one payment, one outcome and one receipt
- Evidence: counts of each before and after

## S11 A lost reply and a retry give the same result

Rule: R6

- Given the customer has paid and the reply to the assistant was lost
- When the assistant repeats the request that started the operation, with
  the same operation key
- Then it receives the same operation in its current state, and nothing is
  duplicated. An operation that has expired or been cancelled stays so; it
  is not quietly quoted again under the same key
- Evidence: both replies, and counts of payments and outcomes

## S12 A restart mid-flow completes once

Rule: R6

- Given a payment has been taken and the business's service stops before
  confirming
- When the service starts again
- Then the payment is settled exactly once: the outcome completes if the
  terms still stand and the business can still accept, and otherwise the
  payment is refunded with the reason (as in S4 and S15)
- Evidence: the state after restart, and counts

## S13 A reused operation key with different contents is rejected

Rule: R6

- Given an operation already started under a key
- When the same key is used with a different item or quantity, or a
  different amount where the caller supplies one
- Then the request is rejected and the original operation is unchanged
- Evidence: the rejection, and the original operation's state

## S14 Uncertain stays pending

Rule: R6

- Given a payment that is neither confirmed nor failed
- When the assistant asks for status, any number of times
- Then the answer is pending, no second payment session is requested from
  the provider, and no outcome is reported until the business has verified
  one
- Evidence: the status replies, and one payment session requested

## S15 Paid but unavailable ends in a refund

Rule: R7

- Given two customers each reach payment for the last available item
- When both payments succeed
- Then one outcome is accepted, the other customer is refunded and told
  why, and stock is never negative
- Evidence: both final states, the refund, and the stock level

## S16 The outcome can be recovered later

Rule: R8

- Given a completed outcome
- When the same customer signs in from a new session with no memory of the
  first, and asks for their orders without supplying any reference
- Then they receive the same reference and the business's current status
- Evidence: the reference from both sessions

## S17 Another customer cannot read it

Rule: R8

- Given customer A's outcome
- When customer B, properly signed in, asks for it by its reference or by
  any listing
- Then B does not receive it, and cannot tell whether it exists
- Evidence: B's request and the reply

## S18 Reports are labelled honestly

Rule: R9

- Given the evidence record for a run
- When a reader checks it
- Then it states whether payment was simulated, sandbox or live, and for
  each host whether it was observed or only reviewed against published
  rules, with dates; and every page the customer sees during a simulated
  payment says it is simulated
- Evidence: the record itself

Test the code that builds the record and the labels on the pages, since the
record is itself produced by the run.

## S19 The assistant's credential is refused at the human step

Rule: R3

- Given the assistant is connected for a customer and holds an approval link
- When the assistant presents its own credential at the human step, or
  tries to sign in there using only what it knows about the customer
- Then it is refused, and nothing is approved
- Evidence: the refusals, and the unchanged state

## S20 A payment whose notification never arrives still completes once

Rule: R7

- Given a payment was taken while the business's service was down, and the
  provider has stopped retrying its notification
- When the service starts again
- Then the business finds the payment by asking the provider, and accepts
  or refunds it exactly once
- And when the reply that carried the payment's identifier was itself
  lost, the payment is still found, by the business's own order reference
- Evidence: the provider's record of the payment, and the final state

If the provider cannot return a payment by the business's reference, this
scenario fails and the gap `payment-not-findable` is recorded. Do not mark
it passed because the order safely stayed pending.

## S21 A customer can withdraw an assistant's access

Rule: R4

- Given a customer has connected an assistant
- When the customer withdraws that access, from behind their own sign-in
- Then the assistant's credential stops working at once, including any
  means it had of renewing it, and another customer cannot withdraw it;
  a request that assistant left awaiting approval can no longer be
  approved, and nothing already committed changes
- Evidence: the assistant's next request being refused, and the refused
  approval of a request it had left pending

## S22 A verified payment for the wrong amount or order is not accepted

Rule: R5

- Given an operation awaiting payment
- When a genuine, verified payment arrives for a different amount than the
  customer approved, or the provider's record of a payment belongs to a
  different order
- Then this order is not accepted on the strength of it, and any money
  taken against this order is refunded with the reason. A payment that
  belongs to a different order stays with that order and is not refunded
  because it was presented here
- Evidence: the final state, the refund, and outcome counts

## The evidence record

Keep one record per run, in this shape, so runs can be compared over time:

```json
{
  "kit_version": "0.6.0",
  "date": "YYYY-MM-DD",
  "subject": "name of the application",
  "payment": "simulated | sandbox | live",
  "hosts": [
    { "name": "", "stage": "none | prepared | submitted | listed | discoverable", "observed": false, "date": "", "note": "" }
  ],
  "scenarios": [
    { "id": "S1", "result": "pass | fail | not_applicable | not_run", "evidence": "path or note" }
  ]
}
```

`date` on a host is the date it was observed working, or, when `observed` is
false, the date its published rules were last read. `note` says which, and
anything else a reader needs, such as "exercised on one machine with a
reference client; not connected to the host". Stage `none` means no packet
has been prepared.
