# Office hours with documentation alone

Start with `oh.py init agent-access --mode docs`. Cite a documentation
URL including its section fragment, for example
`https://shop.test/api#list-bookings`. Record the date read in
`inventory.json`. Mark documented behavior `documented`, and unsupported
inferences `unknown`. Use the described effect to flag a possible write
in the inventory. Confirm what each call changes and whether it can take
or return money with the stakeholder. Documented effects are the finding
for the question.

The queue adds the blocking question OH-31. Present the scanned inventory
and ask if anything a customer can do is missing. Record the answer and
add any missing items with citations or follow-up questions. Continue with
the bank one question at a time.

Use `hand_off` for actions described as writes or charges while their
effects remain unconfirmed. To mark one `needs_approval`, record the
stakeholder's explanation of its effects in `--note` and their decision
for that action in `--action ID=needs_approval`. An action with
`unknown` confidence also needs stakeholder confirmation naming its
action ID for either `open_read` or `needs_approval`. Writes and charges
are ineligible for `open_read`. If the interface only offers a hosted
link, hand the customer to the provider.

The business runs an `adapter` beside the front door. It holds the
platform's API key and turns the fixed private calls into calls to the
documented interface. It must establish one customer's authority before
returning records. For OH-05, recommend a typed email code when the
interface can look up a customer by email. Cite that lookup, confirm how
the identifier is stored and matched in OH-27, and use password
verification only where the interface supports it. If the documentation gives
neither a way to act with one customer's authority nor a way to look up
that customer, record `platform-owned` and stop.

The rendered `OFFICE-HOURS.md` opens with this sentence:

> Written from documentation only. Nothing here was checked against running code.
