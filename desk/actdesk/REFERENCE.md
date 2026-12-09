# Desk reference

The start page, `README.md`, covers running the desk, its tool results and the
booking check. This file holds the rest: guest identity and ending links, the
Poppy file, the WebMCP page script and its visitor cookie, the funnel, the
Shopmonkey adapter, and more check options.

## Guest identity

With `"identity": {"kind": "guest"}`, the desk takes the caller's customer
reference from the first of these that is present:

1. a trusted front door: one `ACT-Door-Assertion: <payload>.<signature>`
   header (see "Front-door assertions" below);
2. a `Poppy-Session` Session JWT that the desk verifies, from a Personal Agent
   listed in `identity.poppy_agents` (see "Poppy sessions" below);
3. a bearer-file token, if `identity.path` or `path_env` is set;
4. the desk's own `act_guest` cookie, on a call from a listed web page (see
   "The visitor cookie" below).

The journal keeps only an HMAC-SHA256 of each Poppy agent and User ID, subject, visitor and assertion `jti`, keyed by
`guest.key` in the state directory (created with mode 0600 on first run).
Losing that file unlinks every guest.
Start 0.6 from a fresh state folder, and never reuse a pre-0.6 or pre-release
state folder: earlier builds wrote contact details that 0.6 doesn't remove.

Without a reference, `offerings` and `availability` work, and `quote`,
`confirm`, `my_bookings`, `status`, `claim_start` and `claim_finish` refuse
with `customer_ref_required`. A reference sees and changes only the bookings of
the customer bound to it. With `customers: "create"`, `quote` takes `name` plus
`phone` or `email` and creates and binds a new customer. It never looks those
details up, so it answers the same whether or not they are a customer's, and an
existing customer's details make a second customer. If the booking system refuses
them (Easy!Appointments refuses an email already in use), the desk tries once more
with the email replaced by its own `guest-<random>@guest.invalid`, keeping the name
and phone, so a known email gets a quote too. That retry is one more booking-system call, so a
known email answers a little slower: an accepted residual, bounded by the limits below. Whether to
keep the retry or always use the placeholder, so staff never see a guest's typed email, is open for
the project to decide. Malformed details, or details refused
again, refuse with `contact_required`. A binding made this way is unverified: when a claim links the same
customer, the desk drops its unverified bindings, and a later quote never replaces a
verified binding. When such a reference claims an
existing customer, its binding moves to that customer; bookings it made before stay
with the customer quote made, and it no longer sees them. A reference can try 3 new
customers a day, and the desk `identity.new_customers_per_hour` (default 20),
counting refused tries; past that, `quote` refuses with `rate_limited` and `retry_after`.

`claim_start(phone)` texts a 6-digit code to the phone on file for that number's customer and answers
the same whether or not the number is known. `claim_finish(phone, code)` from
the same reference binds it to that customer. A code expires after 10 minutes,
allows 5 tries, works once, and is never returned. While a code is
live, a new `claim_start` for that number refuses with `claim_pending`. Limits
count per number, and also per customer when the number matches one: at most 5 codes in
24 hours, 1 minute apart and then doubling up to an hour (`claim_pending`), and
10 wrong tries in 24 hours, which lock the number for 24 hours
(`claim_locked`). The desk issues at most `identity.texts_per_hour` codes an
hour (default 30), counting codes for unknown numbers that send no text, then
refuses every `claim_start` with `rate_limited`. Every limit answers the same
for unknown numbers. Refusals are `claim_invalid`,
`claim_expired`, `claim_locked`, `claim_pending` and `rate_limited`. The journal
keeps a number only as a keyed hash, and a binding only as the booking system's
customer ID, so a guest desk sends no email receipts. The shipped text provider
is a stub for testing only: it writes each code and phone number to the
journal's `outbox` table, and a guest desk refuses to start with it unless
`listen.host` is loopback and `public_url`, if set, is loopback too. To send real texts, define `send_sms(phone, text)` in
the extensions module. Adapters can
supply `find_customer_by_phone(phone, ignoring=())`; otherwise the desk calls
`find_customer` with only a phone. With `customers: "create"`, a guest desk refuses to start
unless that method accepts `ignoring`, since without it one quote with a customer's number
would block their claims. A wrapper that hides a lookup without `ignoring` passes that check, so
claims then answer `unavailable` and the desk logs the method. A number matches the one customer with it that quote didn't make,
else the only customer with it, whoever made it and even after staff changed its phone, else
the oldest that quote made with it and no claim has proved, so a duplicate typed at quote
doesn't block the earlier customer's claim. Several customers that quote didn't make match
none. Residual: whoever first quotes with a number nobody has owns that oldest record, so the
number's owner later claims it, and sees the bookings made on it; the code still goes only to
that phone. A token caller's `find_customer` also leaves out customers quote made, if it takes
`ignoring`, as both shipped adapters do. On Easy!Appointments a token caller whose email a guest
typed first therefore fails to create a customer, the email being in use, until staff merge or
fix the guest's record. The desk remembers those customers in
its state folder, so keep the folder with its booking system: an older copy makes
earlier desk-made customers count as staff-entered, and their duplicates then block
claims. The default `bearer_file` kind keeps the 0.5
behaviour, ignores both reference headers and never issues the cookie.

Through a `Poppy-Session` or the cookie, a `change` or `cancel` quote, and a
`yes` to one, need a binding verified by a claim. An unverified binding (one
made at `quote`) refuses with `claim_required` before the desk reads the booking,
and a refused `yes` leaves the quote open until it expires. Booking, front-door
and token callers need no claim. Claims go by phone, so a customer with only an
email changes or cancels by contacting the business, or through a front door or
a token. `confirm` checks the link again inside its write lock, in the transaction
that takes the approval: a revoke or reset that lands before confirm takes the quote refuses it
(`not_yours` or `claim_required`) and leaves the quote open. Known gaps, both
still refused at `confirm`: a replayed request key can return a fresh change or
cancel quote to an unverified binding, and extension tools that forward quotes
bypass the check at quote time.

### Front-door assertions

Name the front door's secret in `identity.front_door_secret_env` and its
business ID (its `DESKS` key) in `identity.front_door_business`, which is
then required. Both parts of the header are unpadded base64url. The payload is
UTF-8 JSON, without duplicate keys, with exactly `v` (1), `aud` (the business
ID), `ref` (the customer's reference, 1 to 256 base64url characters; omitted
when signed out), `iat` and `exp` (integer Unix seconds) and `jti` (22 or more
base64url characters). The signature is HMAC-SHA256,
keyed by the secret, over `act-door/v1`, a zero byte and the payload part as
sent. The desk accepts a call as front-door only with exactly one such header,
a valid signature, `aud` equal to `front_door_business`, `iat` at most 30 s
ahead, `exp` not yet passed, `exp - iat` at most 120 s, and a `jti` it has not
seen: it keeps each `jti`'s hash until `exp`, across restarts, in its state
folder, so run one state folder per front-door business. A valid assertion
without a usable `ref` is a signed-out front-door call. With a valid assertion
the desk ignores `Poppy-Session` and the cookie.
Any other assertion counts as none, and the desk then also ignores the call's
`Authorization`. `Authorization` and `ACT-Customer-Ref` never make a call
front-door. Keep both hosts on NTP: a desk clock 60 s or more ahead of the
front door's, or more than 30 s behind, refuses every forwarded call.

### Ending links

A customer ends the other links with `claim_finish(phone, code, sign_out_others: true)`:
in the same step that links this reference, the desk unlinks every other reference
bound to that customer, verified or not, and the result gives the number as
`signed_out_others`. A refused claim removes nothing.

The business uses `python3 -m actdesk.links --settings /path/to/desk.json` (or
`--state-dir DIR`):

- `list` prints one line per linked customer: the booking system's customer ID,
  its links, how many are verified, and how many come from each source kind
  (`front_door`, `poppy`, `cookie`). It never prints a reference, and only reads.
- `revoke --customer ID` removes every link to that customer and prints the count.
- `revoke --all --yes` removes every link. Without `--yes` it prints what it
  would remove and exits with 1.

A revoke also deletes the unused codes those references started and any unused
code waiting for that customer (every unused code, for `--all`), and journals
`links_revoked` with the count only (`"by": "operator"` for the business). A
revoked reference is like a new one: it sees no bookings, `status` refuses as
for a stranger, and `confirm` refuses its open quotes. Bookings stay in the
booking system, and other customers' links stay, unlike losing `guest.key`.

## Journal retention

The desk purges its journal (`desk.sqlite3` in the state folder) once at start
and then at most once an hour, on a call to `/mcp`, by the desk's clock:

| Record | Purged | Holds |
| --- | --- | --- |
| `claims` | 24 hours after the code expires, used or not | hashed code, reference hash, customer ID |
| `outbox` (text stub) | 24 hours after it was written | phone number and code |
| `hits` (rate limits, backoffs, locks) | 24 hours after it was written; no limit looks back further | customer ID, number or reference hash |
| `door_jtis` (front-door replay guard) | at the first purge after its assertion expires | keyed hash of the `jti`, its `exp` |
| events `quoted`, `approved`, `declined`, `refused`, `approval_refused`, `quote_expired`, `approval_expired`, `terms_changed`, `orphaned`, `clash`, `cancel_unverified`, `not_booked`, `party_unavailable`, `claim_started`, `claim_refused`, `claimed`, `links_revoked` | after 90 days | customer ID or reference hash, caller kind |
| events `booked`, `changed`, `cancelled` | kept: the booking record, and `status` reads `cancelled` | customer ID, booking ID, time, who approved it |
| `approvals` never confirmed (open past expiry, or declined) | after 90 days; confirming one then answers `approval_unknown` | customer ID, quoted terms |
| `approvals` with a `writes` row, and `writes` | kept: confirm's at-most-once and request replays | customer ID, quoted terms, booking ID, SHA-256 of the request key |
| `guests` (links) | kept | reference hash, customer ID |
| `made` (customers quote created) | kept until a claim proves the customer, else forever | customer ID, keyed hash of the typed number |
| `customers` (bearer-file desks) | kept | alias, SHA-256 of email and phone, customer ID |

Any event kind not listed is kept. The database refuses to delete it, but any
code may delete a listed kind of any age. The funnel counts what remains, so
after 90 days a booking counts as booked with no quote. A failed purge is
logged, and the next call tries again. The state folder's only key is
`guest.key`, which keys every reference, number and visitor hash; the funnel
and approvals use no key of their own. Rotating it unlinks every guest.

## Poppy

The desk serves a signed-out `GET /.well-known/poppy.json` following Poppy 1.0
(personalagentprotocol.org/docs/1.0/spec, section 3): `protocol_version`,
`organization` (`business_name` and the domain of `public_url`, without port 443)
and one `apis` entry of `type` `mcp` whose `url` is `/mcp` on that origin.
`public_url` must be `https://`; `http://` is accepted only for a loopback host.
Without `public_url` the file names the listen address. A desk listening on every
interface (`0.0.0.0` or `::`) without `public_url` answers 404 instead.

### Poppy sessions

A guest desk accepts Poppy 1.0 Session JWTs (spec section 5) only from the
Personal Agents it lists by their exact `client_id` URL:
`"identity": {"kind": "guest", "poppy_agents": ["https://agent.example/agent.json"]}`.
Each is `https` (`http` only for `localhost`, `127.0.0.1` and `[::1]`), with a
path and no query or fragment. An empty or absent list accepts no Poppy
sessions. The desk fetches only these URLs and the `jwks_uri` each names on its
own origin, never a URL from a request: no redirects, 3 s in all, at most
64 KiB, cached for `max-age` between 1 minute and 1 hour (default 5 minutes).
An unknown key ID, or a failed fetch, refetches at most once a minute per agent;
a failed fetch keeps keys that haven't expired. A slow agent delays only its own callers.

On each call the desk checks, as spec 5.2 and 5.3 require: `Poppy-Version` 1.x;
`typ` `poppy-session+jwt`, `alg` `ES256` and a listed `iss`; `aud` the desk's
origin (from `public_url`, lowercase, without port 443); `htm` and `htu` the
call's method and that origin's `/mcp`, compared exactly (RFC 9449 would
normalise case and default ports); `iat` at most 60 s old or 10 s ahead; `sid`, `sub` and
`jti` present; no `ath`; the `poppy_dlg` delegation (`typ`
`poppy-delegation+jwt`, `ES256` or `PS384`, signed by its `kid` in `jwks_uri`,
the same `iss`, unexpired, at most 24 hours); then the JWT's signature by the
delegated key, whose thumbprint is its `kid`; and that the key hasn't signed for
another `sub` while one of its delegations lasts (5.2). When `iss` is listed, a
failure answers HTTP 400 `{"error": "invalid_session"}`, or `version_unsupported`
for `Poppy-Version`, and logs the reason, never the token, at most once a minute
per agent and reason; a failed key fetch logs only the error's class. Otherwise,
or with `Authorization` or a front-door assertion, the header is ignored and the
caller is signed out.
The reference is a keyed hash of `client_id` and `sub`, so a new delegated key
or `sid` stays the same customer. The journal never holds the JWT. No real
assistant has been tested; only `actdesk/testing/poppy_agent.py`.
Hosting: each call naming a listed agent costs up to two pure-Python ES256
checks (about 15 ms each), so put a rate limit in front of a public desk.

Quotes carry an `operation` shaped like the Poppy operations extension, version 3:
`operation_id` (the `approval_id`), `revision` (the `fingerprint`), `summary`
(the `ask`), `terms`, and `expires_at` (RFC 3339, the last instant the quote is
accepted). `at_most_once: true` states that the desk performs each approved quote
at most once. A `confirm` result about the customer's own approval carries the same
two fields. A quote lasts `quote_expiry_minutes` (default 10). After that,
`confirm` refuses with `quote_expired` and offers a fresh quote.

`confirm` takes an optional `approved_by`: `person`, `agent`, or Poppy's `user`,
which is journaled as `person`. An absent value is journaled as `unknown`.

The desk does not declare `extensions.operations` in `poppy.json`. Until it does,
two differences from Poppy stay open: a fresh quote gets a new `operation_id`
rather than a new revision of the same one, and `revision` does not change with
`expires_at`.

`python3 -m actdesk.funnel --settings /path/to/desk.json` (or `--state-dir DIR`)
prints counts of quoted, approved, booked (including changes and cancellations),
refused, expired and `orphaned`, per caller kind (`front_door`, `poppy`,
`token`, and `cookie` once a page visitor has quoted). Quoted
counts every quote issued, including the fresh quote after an expiry and each
replay of an expired request. It prints counts only. To list or revoke
links, use `python3 -m actdesk.links` (see "Ending links").

## Tools on the business's own page (WebMCP)

The desk serves `/webmcp.js`, built from the same tool list as `tools/list`. A
page that includes it registers each tool with `document.modelContext.registerTool()`
from the WebMCP draft of 2026-12-04, so a browser's assistant can call the tools
on that page. `confirm` and `claim_finish` carry `consequentialHint: true`.
Each call is a `tools/call` request to the desk's `/mcp`, sent with the
browser's credentials. Page calls carry no bearer token. On a bearer-file desk
they get 401; on a guest desk they use the visitor cookie.

```html
<!-- On https://shop.example, with the desk at https://desk.shop.example -->
<script src="https://desk.shop.example/webmcp.js"></script>
```

Calls from the page come from the page's origin. List that origin in
`allowed_origins`, for example `"allowed_origins": ["https://shop.example"]`.
Each entry is an exact `https://host[:port]` origin; `http://` is accepted
only for `localhost`, `127.0.0.1` and `[::1]`. The desk answers CORS only for
listed origins and refuses all others. The default empty list allows the
desk's own origin only, and the desk then does not serve `/webmcp.js`.

### The visitor cookie

On a guest desk, the first `/mcp` call from a listed origin that carries no
other reference gets an `act_guest` cookie with `HttpOnly` and `Path=/mcp`,
plus `Secure; SameSite=None; Partitioned`. A desk listening on loopback without
an https `public_url` sends `SameSite=Lax` without `Secure` instead, for local
testing; that works only when the page and the desk use the same host name, since
`localhost` and `127.0.0.1` are different sites. The desk never issues it to an unlisted origin, to a call without an
`Origin`, or to a front-door call.

The cookie is sealed with an HMAC, keyed by `guest.key`, over the origin it
was issued to. From another listed origin, or altered, it counts as signed out,
and the desk does not replace it; an unlisted origin gets 403. The journal keeps only a keyed hash of the
visitor ID. The cookie ranks after the front door, `Poppy-Session` and a bearer
token. A new visitor becomes a new customer at `quote` (with
`customers: "create"`); a returning customer links with `claim_start` and
`claim_finish`. The desk sends `Access-Control-Allow-Credentials: true` to
listed origins only.

Put the desk on the same site as the page, such as `desk.shop.example` for
`shop.example`. Browsers that block third-party cookies, as Safari does by
default, drop the cookie of a cross-site desk, so booking from a cross-site
page needs third-party cookies. Without the cookie each call is a new visitor:
`quote` creates a customer, `confirm` refuses it with `not_yours`, and the
funnel counts that customer as `orphaned`. The cookie has not been tested in a
real browser.

## Shopmonkey

`actdesk.adapters.shopmonkey:Shopmonkey` books Shopmonkey appointments through
its public v3 API. It was built from the docs alone and has never run against
the real API. Its setup, settings, assumptions, race window and known gaps are
in `adapters/shopmonkey.md`; the loopback fake is
`actdesk/testing/shopmonkey_fake.py`. Shopmonkey allows several customers to
share an email or phone. The adapter then raises `ambiguous_customer` and binds
none of them. A bearer-file desk refuses with `customer_not_found`. On a guest
desk, `claim_start` for a number that several customers share, apart from those
quote made, sends no text but answers as it does for any number, so a shared
number can't be claimed.

## More booking-check options

To exercise the price journey, add `price_change` with a test-only `service` ID
and a different integer price in `cents`. Implement the optional adapter method
`set_test_price(service, cents)` on the adapter for the disposable test copy.
The checker calls it to set the new native price and again to restore the original
price. For Easy!Appointments, a local test adapter subclass can implement the
hook with `PUT services/{id}` and a `price` amount in the service's currency units.
Adapters exposing the fake's `fail_next` control also exercise a lost native reply.

The legacy command accepts `--mcp URL --tokens FILE --adapter MODULE:CLASS
--adapter-settings FILE`. On that path `zone`, `notice_minutes`, and
`request_id_meta_key` can still be supplied in the adapter settings' `check` object.
