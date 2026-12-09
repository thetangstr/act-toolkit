# Beyond the first purchase

The rules and scenarios elsewhere in this kit are written around one
purchase. This file covers what comes after and around it: starting
something that recurs, changing it, pausing it, ending it, asking for money
back, and closing the account.

Use it when the workflow you are connecting does any of these:

- starts something recurring, or a trial that turns into one;
- changes what the customer already has (plan, quantity, seats, add-ons,
  a booked time);
- offers something limited that can run out: time slots, stock, places;
- stops the customer at a limit until they pay or change what they have
  (a usage allowance, a feature of a dearer plan, a paid add-on);
- pauses, resumes, cancels or removes something the customer already has;
- returns goods or asks for a refund on an accepted order;
- closes the customer's account.

For a single purchase with nothing recurring, record every scenario in this
file as not applicable, with that reason.

It is still one workflow per plan. Each of the actions above is its own
workflow, with its own interview, plan and scenarios. What this file adds is
what those plans share, and how to prove they work together.

## The commitment

A **commitment** is what the customer currently holds with the business:
what they are entitled to, what they will be charged and when, and until
when. An order awaiting pickup, a subscription, a booking and a trial are
all commitments.

The business's system of record owns the commitment. Every workflow in this
file reads it, changes it, and reads it back. Before planning, find where
the commitment is stored, where its future charges are scheduled, and what
actually grants the service (the check that lets the customer in, ships the
parcel, or holds the time slot). Those are often three different places,
and a change that reaches only one of them is the most common defect.

## How each rule applies

**R1 Concrete terms.** For something recurring, the terms include: the
price now, the price of each later charge if it differs, the period, the
date of the next charge, what happens when a trial ends, and how to stop.
For a change, the customer sees before and after: what they have now, what
they will have, what is charged or credited today, what each future charge
becomes, when the change takes effect, and anything they lose (access,
seats, stored data, a time slot) and whether it can be got back.

**R2 Bound approval.** An approval is bound to the version of the
commitment it was shown against, as well as to the terms. If the commitment
has moved since the preview (it renewed, someone else on the account
changed it, the business withdrew the plan) the approval commits nothing.

**R3 A human approves.** A human step is required for any change that takes
money now, raises a future charge, or cannot be undone. For changes that
only lower what the customer pays and can be reversed, such as cancelling
at the end of the period, the business's own policy decides whether the
assistant may do it alone. Ask; do not decide for them.

An approval given when a subscription started covers later charges only on
exactly the recurring terms the customer was shown. It does not cover a
changed price, a changed period or a different plan. What the business does
when recurring terms change (fresh approval, or notice and a right to
leave) is its policy. Record it; never assume the old approval carries
over.

**R4 Identity comes from sign-in.** A grant names which of these actions
the assistant may request. Withdrawing the assistant's access changes
nothing about the commitment: nothing is cancelled and nothing stops being
charged. Closing the account ends every grant. Where an account has several
people, who may change or end the commitment comes from their role in the
business's records, never from what the assistant says.

**R5 The system of record confirms.** The outcome of a change is the
commitment as read back from the system of record. Many of these outcomes
involve no payment, and they are confirmed the same way. A confirmed
cancellation states the date it takes effect, how long access lasts, and
that no further charge is scheduled. If the promised outcome is that a
service is usable, confirm from whatever grants the service, not from the
payment: paid is not the same as active.

**R6 Replays are safe.** A repeated request to change, cancel or refund
applies once. Two requests that compete (a cancellation and a renewal
landing together, a downgrade and an added seat) end in one of the two
orders the business defines, never a mixture. After a cancellation or a
closure, no scheduled charge remains. "Pending" has a limit: the business
states how long a change may stay pending, and at that limit it is either
completed or undone and the customer is told.

**R7 Paid but not accepted is handled.** The same holds for money owed back
later. A refund or credit follows the business's stated policy. It is
reported as requested until the payment provider confirms the money was
returned. Refunds for one payment never add up to more than was paid. If
the business withdraws something the customer has paid for, the customer is
refunded what the policy says and told why.

**R8 Recoverable and private.** In a later session the same customer reads
the commitment as it is now, and what changed and when. When an account
closes, the business says at that moment what will remain readable and for
how long, and that is what a later session finds.

**R9 Honest labels.** A moved clock is called a moved clock. A renewal
tested by advancing time in a test setup is reported that way.

## More interview questions

Ask these after the twelve in `interview.md`, under the same discipline: an
unanswered question is a named gap, never a guess.

| # | Question | A complete answer | If unanswered, record gap |
|---|---|---|---|
| 13 | What does the customer hold, and where is it recorded? | The commitment, the record that holds it, where future charges are scheduled, and what actually grants the service. | `commitment-undefined` |
| 14 | What recurs, and on what terms? | Period, price now and later, trial length and what it turns into, and what the business does when recurring terms change. | `recurring-terms-undefined` |
| 15 | Which changes can a customer make, and when does each take effect? | For each change: immediate or at period end, what is charged or credited, and what is lost. | `change-policy-undefined` |
| 16 | Which of these may an assistant do without a human step? | A list, from the business. Empty is a complete answer. | `standing-permission-undefined` |
| 17 | How long may a change stay pending? | A limit, and what happens when it is reached. | `pending-limit-undefined` |
| 18 | What happens when an account closes? | What ends, what is refunded, what stays readable and for how long, and whether it can be reopened. | `closure-policy-undefined` |
| 19 | How does a new customer get an account, and get back in if locked out? | The existing sign-up and recovery, and whether any part may start from an assistant. | `sign-up-undefined` |

| 20 | What is limited, and how is it kept for a customer who is deciding? | What can run out (time slots, stock, places), where the live count is, how long something is kept for a customer before they commit, and who or what the business does not serve. | `availability-undefined` |

| 21 | What can stop a customer part-way, and what lifts it? | Each limit (an allowance used up, a feature they do not have, an add-on they have not bought), where the current use is recorded, every way the business sells to lift it with its price and terms, and what the business does when the allowance simply renews later. | `limits-undefined` |

Sign-up and recovery are usually better left to the business's own pages,
with the assistant handing the customer to them. That is a legitimate plan.
Say so, and do not report an account as created until the business's
records show it.

## Scenarios

These follow the same form and the same discipline as `acceptance.md`.
Where a scenario needs time to pass, move the clock in your test setup and
say so in the evidence.

## C1 Recurring terms are shown in full

Rule: R1

- Given an offer that recurs, or a trial that becomes one
- When the assistant asks for a preview
- Then the business returns the price now, the price and date of the next
  charge, the period, what happens when any trial ends, and how to stop;
  and the human step shows the same values
- Evidence: the preview as returned, and the human step as displayed

## C2 A change shows before and after

Rule: R1

- Given a customer with an existing commitment
- When the assistant asks for a preview of a change to it
- Then the business returns what the customer has now, what they will
  have, the amount charged or credited today, each future charge, the date
  the change takes effect, and anything lost
- Evidence: the preview, and the commitment it was computed from

## C3 An approval is stale once the commitment has moved

Rule: R2

- Given a preview of a change the customer has seen
- When the commitment changes before they approve (it renews, another
  person on the account changes it, or the business changes it), and they
  then try to approve
- Then nothing is committed and a new preview is required
- Evidence: the commitment's version at preview and at approval

## C4 The assistant alone cannot raise what the customer pays

Rule: R3

- Given a customer with an existing commitment and a connected assistant
- When every operation available to the assistant is called, in any order,
  with any arguments, and no person acts at the human step
- Then nothing is charged, no future charge rises, nothing irreversible
  happens, and the only changes made are ones the business listed as
  allowed without a human step
- Evidence: the calls made, and the commitment and charges before and after

## C5 Changed recurring terms are not charged under the old approval

Rule: R2

- Given a subscription the customer approved at one price
- When the business changes the recurring price or period, and the next
  charge date arrives
- Then what happens is what the business's recorded policy says, and no
  charge at the new terms is taken on the strength of the old approval
  alone
- Evidence: the policy, the charge or its absence, and the terms it used

## C6 A renewal is charged once

Rule: R6

- Given a subscription due to renew
- When the renewal runs, and it is retried, its notification is delivered
  twice, or the service restarts part-way
- Then there is one charge for the period and one period granted
- Evidence: counts of charges and periods, before and after

## C7 A cancelled commitment is never charged again

Rule: R6

- Given a customer has cancelled, and the business has confirmed it
- When time moves past the date the next charge would have fallen on
- Then no charge is taken, no charge is scheduled, and access ends when the
  confirmation said it would, not before
- Evidence: the confirmation, the schedule after cancelling, and the
  charges after the date

## C8 An outcome with no payment is confirmed by the system of record

Rule: R5

- Given a change that moves no money, such as starting a free trial,
  pausing, or cancelling at the end of the period
- When the assistant reports the result
- Then what it reports was read from the system of record after the change,
  and a request the business has not yet applied is reported as pending
- Evidence: the read that followed the change, and what was reported

## C9 Paid is not reported as active

Rule: R5

- Given a payment has been taken for a service that must be switched on
- When switching it on fails
- Then the customer is not told the service is active; it is reported as
  pending until the limit, and then either switched on or refunded with
  the reason
- Evidence: what grants the service, the status reported, and the final
  state

## C10 A change replaces, it does not duplicate

Rule: R5

- Given a customer changes plan, quantity, seats or add-ons
- When the change takes effect
- Then the customer holds the new thing and not the old one as well, in
  three places: the commitment, the schedule of future charges, and what
  actually grants the service
- Evidence: all three, before and after the effective date

## C11 A repeated or competing change applies once

Rule: R6

- Given a customer with an existing commitment
- When the same change is requested twice, or two different changes land
  together (a cancellation with a renewal, a downgrade with an added seat)
- Then the repeated change applies once, and the competing changes end in
  one order the business defines, with money and entitlements that match
  that order
- Evidence: the requests, the final commitment, and counts of charges and
  refunds

## C12 Money owed back is returned once, and not reported early

Rule: R7

- Given an accepted order or a paid period that the business's policy
  says can be refunded in full or in part
- When the customer asks for it, and asks again
- Then the refund is given once, the total refunded never exceeds what was
  paid, stock or entitlement is adjusted to match, and the status says
  requested until the provider confirms the money was returned
- Evidence: the provider's record, the totals, and each status reported

## C13 A pending change resolves by its limit

Rule: R6

- Given a change that is neither completed nor failed
- When the business's stated limit for pending is reached
- Then the change is completed or undone exactly once, and the status the
  customer reads says which and why
- Evidence: the limit, the state before it, and the state after

## C14 Withdrawing the assistant leaves the commitment alone

Rule: R4

- Given a customer with a subscription and a connected assistant
- When the customer withdraws the assistant's access
- Then the assistant's credential stops working, and the subscription, its
  schedule and the service are unchanged
- Evidence: the refused request, and the commitment before and after

## C15 Closing the account ends charges and access by grant

Rule: R4

- Given a customer with a commitment and a connected assistant
- When the customer closes their account, at a human step
- Then every grant stops working, no charge remains scheduled, what the
  policy says is refunded is refunded, and the customer was told what
  stays readable
- Evidence: the schedule, the grants and the refunds after closure

## C16 The current state can be recovered later

Rule: R8

- Given a commitment that has been changed, cancelled or closed
- When the same customer signs in from a new session with no memory of the
  first, and asks what they have without supplying any reference
- Then they receive the commitment as it is now and what changed and when,
  within what the closure policy keeps readable; and another customer,
  properly signed in, receives nothing and cannot tell whether it exists
- Evidence: the replies to both customers

## C17 The whole chain reconciles

Rule: R5

- Given each workflow has been connected and passes its own scenarios
- When one customer goes through them in order (start, change, cancel or
  return, withdraw the assistant, close the account)
- Then at the end the money taken less the money returned equals what the
  policies say the customer owes, no charge is scheduled, nothing is still
  granted, and each step's confirmation matched the records at that step
- Evidence: the ledger of charges and refunds, the schedule, and the
  commitment after each step

## C18 What is offered is what is really available

Rule: R5

- Given something limited: time slots, stock, or places
- When the assistant asks what the customer can have
- Then every option returned was read from the business's live records at
  that moment and can be taken; when there is nothing, the answer says so
  and gives what the business offers instead (the next free time, a
  waiting list, or nothing); when the business does not serve this
  customer or this need, the answer says that, and it is not an error
- Evidence: the live records at the time, and each of the three answers

## C19 Something kept for the customer is kept until a stated time

Rule: R2

- Given the business keeps a slot or an item for a customer while they
  decide or pay
- When the preview is returned, and then the stated time passes with no
  approval
- Then the preview said until when it is kept; before that time nobody
  else can take it; after it, it is free for others and the old preview
  commits nothing. A payment the customer made in time is still honoured,
  as S8 says. When keeping starts is the business's decision. If it
  starts before the customer has approved anything, an assistant acting
  alone cannot keep more than the business allows one customer, and so
  cannot shut other customers out
- Evidence: the preview, another customer's attempt before and after the
  time, and the state of the slot or item

## C20 Moving a booking leaves one booking

Rule: R6

- Given a customer with a confirmed booking
- When they move it to another time, the request is repeated, or the new
  time turns out to be taken
- Then they hold exactly one booking: the new one if the move succeeded,
  the old one unchanged if it did not. The old time is free for others
  only once the new one is confirmed. Anything paid carries over or is
  charged or returned as the business's policy says, once
- Evidence: the bookings and both times before and after, and the charges
  and refunds

## C21 A blocked action says what is blocked and what would lift it

Rule: R1

- Given a customer whose plan, allowance or add-ons do not cover what
  they have asked for
- When the assistant requests it
- Then nothing is done and nothing is charged, and the answer is not a
  bare failure. It says what was refused; which limit refused it and the
  current use against it; every way the business sells to lift it, each
  with the amount due today, each later charge and its date, and when it
  takes effect; whether waiting lifts it and when; and the one next step
  for each. Every figure is read from the business's records for this
  customer, and the same figures appear at the human step
- Evidence: the answer, the records it was computed from, and the charges
  before and after

## C22 A way to pay is not a payment

Rule: R5

- Given the customer chose one of the ways in C21 and was handed to the
  human step or the payment page
- When they approve and pay, decline, or leave without finishing
- Then until the business's records show the new entitlement, every
  status says it is not yet in place, and the refused action stays
  refused. If they decline or leave, they hold exactly what they held
  before, owe nothing, and nothing is scheduled. A link having been
  issued, opened or returned from is never reported as paid or active
- Evidence: the status at each point, the commitment and schedule before
  and after, and the provider's record

## C23 The refused action continues once, after the entitlement is read back

Rule: R6

- Given the records now show the entitlement that lifts the limit
- When the assistant reads it back and makes the refused request again,
  and that request is repeated or its reply is lost
- Then the action happens once, counted once against the new allowance.
  The business does not carry out the refused request by itself because
  payment arrived, unless the customer was told at the human step that it
  would. If the entitlement is paid for but not yet switched on, C9
  applies
- Evidence: the read of the entitlement, the requests, and the count of
  what was done

C17 is the only scenario that spans workflows. Run it after the separate
plans are built. Passing every workflow on its own does not show they work
together.
