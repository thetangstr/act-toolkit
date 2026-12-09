# Toolkit changelog

## 0.6.0

The export script pins one desk commit and uses it unless `--desk-commit`
names another. `EXPORT.json` records the commit. The pin assumes the desk's
changes land as a merge commit. If they are squashed or rebased, repin to the
merged commit.

- The desk can serve customers who have no token file. Guest identity takes
  the customer's reference from a trusted front door, a `Poppy-Session` header
  or a page cookie, creates a new customer at `quote` from the name plus a
  phone or email, and links a returning customer's bookings with a 6-digit
  phone code (`claim_start`, `claim_finish`). The only text provider shipped
  is a test stub, and a guest desk refuses to start with it off loopback.
  Guest desks send no email receipts.
- The desk publishes a signed-out Poppy file, `/.well-known/poppy.json`.
  `quote` and `confirm` results carry the terms in plain words and as data, an
  operation ID, the expiry and "performed at most once". `confirm` accepts an
  optional `approved_by` (`person` or `agent`). Quotes expire after 10 minutes
  by default. `python3 -m actdesk.funnel` counts quotes, approvals, bookings,
  refusals, expiries and orphaned customers per caller kind, with no personal
  data.
- The desk serves `/webmcp.js`, which a business page includes to offer the
  desk's tools to an in-browser assistant. `confirm` and `claim_finish` are
  marked consequential.
- Poppy and WebMCP have been tested only with test clients and stubs, never
  with a real assistant or browser.
- The desk includes a Shopmonkey adapter. It has been tested only against its
  loopback fake, never a real Shopmonkey account.
- `START.md` and the README point to the desk's `REFERENCE.md` for guest
  identity, Poppy and WebMCP.
- The front door can forward the eight desk tools to booking desks listed in
  a `DESKS` map, one business per desk. Each desk sees its own opaque
  reference for a signed-in customer, never the sign-in subject. The key for
  those references and the business IDs must never change, or customers must
  link their bookings again. Every result names the business.
- The front door no longer sends the desk's secret or a bare customer
  reference. Each forwarded call carries a signed `ACT-Door-Assertion` that
  names the business and the reference, lives 60 seconds and works once, so a
  captured request can't be replayed. A desk that trusts a front door needs
  `identity.front_door_business`, the business ID the front door signs for.
- The gates before public exposure are built, each test first and reviewed:
  - Through a Poppy session or a page cookie, a change or cancel needs a link
    the customer verified with a phone code. `confirm` checks the link again
    as it takes the quote, so a revoke can't race it.
  - A customer can sign every other assistant or browser out as they link
    (`claim_finish` with `sign_out_others`, which the front door forwards),
    and the business can list and revoke links with `python3 -m actdesk.links`.
  - The desk takes a `Poppy-Session` only as a Session JWT it verifies, from a
    Personal Agent listed in `identity.poppy_agents`. None is listed by
    default. A listed agent's failed session gets HTTP 400.
  - The front door signs each forwarded call with a single-use assertion (the
    entry above).
  - The desk purges its journal: codes, texts and rate-limit rows a day after
    they expire, funnel and refusal events and unconfirmed quotes after 90
    days. Booking records stay. This is the retention the project decided.
  - A quote never looks a guest's contact up, so it answers the same whether
    or not the contact is a customer's. This closes the enumeration policy,
    apart from the timing decision below.
- A 0.6 desk must start from a fresh state folder. Never reuse a state folder
  from before 0.6: earlier builds wrote contact details that 0.6 doesn't
  remove.
- The short survey adds an evaluation of what to expose: products, lookups,
  workflows, and what stays with the platform. Read-only lookup tools follow
  a contract: a JSON object, no writes, and exact prices as `price_cents` and
  `currency`, or `null`.
- The aim is now worded as "bookable in chat, with measured completion". The
  kit check fails on a few common phrasings of a ranking claim, not on every
  ranking claim.

- **Desk size.** The desk plus the Easy!Appointments adapter is 3,227 lines,
  measured as in 0.5, within the 0.6 cap of 3,250 that the project set on
  2026-12-08. The gates' safety code was not cut to fit. The cap was 2,650
  and then 3,000 on 2026-12-07, and the 0.5 limit was 2,000.

Open decisions, for the project:

- **Easy!Appointments email timing.** When the booking system refuses a
  known email, quote retries once with a placeholder email the desk owns, so
  a known email takes one more booking-system call than an unknown one. The
  alternative is always using the placeholder, which keeps no guest's real
  email in the business's records.
- **The page cookie is untested in a real browser.** Browsers that block
  third-party cookies, such as Safari by default, break booking from a page
  on another site.

## 0.5.1

These changes came from a held-out LibreBooking result. Any later LibreBooking
comparison is therefore no longer held out.

- `START.md` and the short survey define a relayed yes: the assistant shows
  the exact terms, then maps the customer's reply to exactly `yes` or `no`.
  The desk's `confirm` takes only that token. If the reply is unclear, ask
  again instead of calling `confirm`. Never ask for the customer's words
  verbatim, and don't cap or parse them in the tool.
- A builder without a shipped adapter still runs the shipped desk and writes
  only an adapter module from the template. The desk is the server: don't
  write your own server or booking tools; add read-only tools only through
  step 4.
- `START.md` points to the adapter guide for budget and retry rules and to the
  README for how tool results arrive, instead of repeating them.
- The kit check fails if `START.md` or the survey drops either statement.

## 0.5.0

- The export includes a runnable Python booking desk with an Easy!Appointments
  adapter. Configure it and launch it from your business workspace. The desk
  keeps state outside the read-only toolkit.
- The five-step start and its linked instructions take about 22 KB to read.
  The optional short survey adds about 1.5 KB.
- The adapter test checks a booking-system connection against a disposable
  test copy. The check drives booking journeys through the running desk and
  verifies outcomes in the booking system.

The shipped adapter supports Easy!Appointments only. Customer approval is by
relayed yes only. The code and card routes are not yet available.

The comparison results will be published separately.
