# ACT · Agent Commerce Toolkit

ACT is a toolkit for a pilot in which a small business's customers would see
openings and book from their own AI assistant. So far it has booked only in
tests: the demo below books a fake tire shop.

[![CI](https://github.com/thetangstr/act-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/thetangstr/act-toolkit/actions/workflows/ci.yml)

*What ChatGPT displayed in one chat on the web, in our Dec 4, 2026 test,
quoted here as text. First, the approval card of a separate practice hold on
the web, for 9:00 in the same chat, that was never booked. Then the
confirmation of the booking, EA-9, at 10:00: a person on our team, playing the
customer, clicked approve. A second practice hold, on iPhone for 9:15, was
also never booked; the pilot page quotes it. The studio was an
Easy!Appointments test business we made up, and the desk was an earlier test
build. Nothing has run on a real shop, and this release's ChatGPT path has
never been run end to end.*

> Total $95.00\
> Due now $0.00\
> Deposit $0.00\
> Cancellation This test desk books a new appointment only.\
> This approves an instant booking.\
> Waiver · Read it here\
> Your name\
> Approve and book · Not now

> Your booking is confirmed!\
> Booking confirmation ID: EA-9\
> Total price $95.00 USD\
> Paid now $0.00\
> Due at appointment $95.00\
> Booking status: Confirmed\
> Approval status: Accepted

For shop owners: [the ACT page](https://thetangstr.github.io/act-toolkit/).

![The demo in a terminal: a test assistant asks a made-up tire shop's desk what it can book, the desk quotes the exact terms, the customer says yes, and the fake shop records one booking, even when the same yes arrives twice.](docs/demo.gif)

## Try it in 60 seconds

You need Git, Bash and Python 3.11 or later (on a minimal Linux install, also
`tzdata`, the time-zone data). No keys, no accounts, no model, and no network
after the clone.

```sh
git clone https://github.com/thetangstr/act-toolkit.git && cd act-toolkit
scripts/demo.sh
```

The demo starts a fake tire shop, a test assistant and the **desk**: the small
server that answers the assistant and writes bookings into the shop's system.
Everything runs on 127.0.0.1. It plays one conversation, shows the booking as
the shop records it, and stops everything. It takes a few seconds after the
clone. You will see:

```text
Customer: "What can I book?"
Desk: Demo Tire Shop offers Tire rotation ($49.99, 60 min), Mount and balance ($120.00, 90 min).
...
Desk: Here are the exact terms. The assistant shows them to the customer word for word:
  "Book Tire rotation for 1 on Thursday, December 10, 2026, 8:00 AM for 60 minutes
  with Bay 1? $49.99. Pay at the visit. Nothing is due now. ... Please say yes to confirm."
Customer: "Yes, book it."
Assistant passes on: yes
Desk: Booked Tire rotation on Thursday, December 10, 2026, 8:00 AM. The total is $49.99. Your booking ID apt_14.
...
The fake shop's own record of the booking (GET /v3/appointment/apt_14):
  id: apt_14
  service: Tire rotation
```

The desk is bundled in [desk/](desk/README.md): the desk's `actdesk/` package
at the commit this toolkit pins, under the MIT license, with its test notes
rewritten for this public copy as desk/README.md says. The demo runs it from
there, so it needs no other repository. Run the demo from this repository's
top folder. If you have a clone of the desk's own repository, run
`scripts/demo.sh --desk-repo PATH` to use it instead: the path may be relative,
the clone must contain the pinned commit, and the demo reads that commit
without changing the folder. For a developer outline of the same steps by
hand, see [Try the desk on this computer](toolkit/TRY.md).

## What we saw on Dec 4, 2026

What we report from our own test runs on Dec 4, 2026:

| Assistant | Result | What we saw |
| --- | --- | --- |
| ChatGPT | Booked | On the web, in our Dec 4 run. A person on our team, playing the customer, saw the terms and approved. The quotes above are from it. |
| Gemini | Booked | On the web, in our Dec 4 run. A person approved. |
| Muse | Partly | Booked in our Dec 4 run, but our test agent typed the approval. Muse asked permission about 3 times per tool call, in our Dec 4 run. |
| Claude | Partly | Booked in our Dec 4 run, but our test agent typed the approval. |

These are our own notes from those test runs. Only the ChatGPT run is quoted
here, from what ChatGPT displayed; no logs or images from the runs ship in
this repository.

Every run used a made-up massage studio, a test copy of its booking system
(Easy!Appointments) and an earlier test build of the desk. That build took the approval differently
from this release: a card in ChatGPT, and in the others a one-time code that
the customer types. In the Claude and Muse runs our test agent typed the code, so
no customer approved, and we count those as partial. This release has run only
on the bench, against fakes, as in the demo: this release's ChatGPT path has
never been run end to end. Nothing has run on a real shop.

**How a customer reached the desk on Dec 4.** The assistants did not find
ACT's desk on their own; we added it. In every test, we added it to the
assistant by its address:

- **ChatGPT:** a manual connector setup: a custom plugin (Plugins, Add, Add
  custom MCP server) on a Pro account. The plugin showed the review status
  "Development".
- **Gemini:** as a custom app (Settings, Connected Apps, Custom) on a personal
  Google account.
- **Claude and Muse:** as a custom connector. Both were blocked behind a
  Cloudflare quick tunnel and worked on another host.

We have not submitted ACT to any assistant's app directory.

## How the customer's yes works

The desk books only when its `confirm` tool receives `answer: "yes"` for one
quote. The assistant is meant to show the customer the quote's exact terms,
then pass on the customer's reply as `yes` or `no`. **The desk cannot tell
whether a person said yes.** An assistant that sends `yes` on its own gets a
booking. `confirm` also takes an optional `approved_by` (`person` or `agent`);
that is the assistant's own word, and the desk records it but cannot check it.

What the desk does check:

- The yes names one quote, made for the same customer, within 10 minutes by
  default.
- If the terms changed since the quote, such as the price or time, it refuses
  with `terms_changed`. A new quote needs a new yes.
- It books a quote at most once. A retried yes returns the same booking; the
  demo shows it.

Some assistants also ask the person before a tool that makes changes runs.
That is the assistant's choice, not the desk's. On Dec 4, ChatGPT and Gemini
asked before writes; Claude, in its Auto permission mode, asked nothing.

## What ACT is not

- **Not payments.** Nothing is charged, and no payment has been tried: there is
  no payment proof. Discovery and payment stay with the platform or the
  business's own checkout.
- **Not hosting.** You run the desk and the front door, at an address you choose.
- **Not proven on a real shop.** No live Shopmonkey: the Shopmonkey adapter
  has met only its fake.
  The Easy!Appointments adapter has run only on test copies.
- **Not yet for every auto-shop job.** The Shopmonkey adapter books one canned
  service at its list price. It does not take vehicle details (year, make,
  model, VIN); it attaches a vehicle only when the customer has exactly one on
  file. It has no multi-line quotes and no work priced after inspection.

## Other safeguards

- **Your own bookings only.** A customer sees and changes only their own bookings.
- **No secrets in settings.** Settings name environment variables; keys stay in them.

## Book by chatting in your own ChatGPT

This is step 2. **We have not run it end to end with this release**, so treat
it as an outline.

1. The demo's test assistant signs its requests; ChatGPT doesn't. So a customer
   signs in through the toolkit's front door, which forwards to the desk. Run
   the stub business, the desk and the front door on 127.0.0.1, as in
   [Try it on loopback](toolkit/front-door/README.md#try-it-on-loopback).
2. Give the front door a temporary HTTPS address, such as a quick tunnel, and
   set `PUBLIC_URL` to it. The front door listens on 127.0.0.1 at that
   address's port, 443 by default; point the tunnel there, and set
   `TRUST_PROXY=1` if the tunnel ends TLS.
3. In ChatGPT on the web, add a custom plugin with that address plus `/mcp`,
   as above. On Dec 4 we used a Pro account with no sign-in; this path needs
   OAuth sign-in, which we have not tried in ChatGPT. We have not tried other
   plans.
4. Sign in as one of the stub's test customers, and ask ChatGPT to book.
5. Stop the tunnel when you finish. While it runs, anyone with the address can
   reach the sign-in page.

## Set it up for your shop

The aim is a business that is bookable in chat, with measured completion: the
builder's desk check measures which scripted journeys complete against a
disposable copy of the booking system.

Paste this to your coding agent, from your business's own folder:

```text
Set up the ACT booking desk for this business.
The ACT repository (a clone of thetangstr/act-toolkit) is at ACT_PATH.
1. Run ACT_PATH/scripts/export-toolkit.sh ./act-export
   and move ./act-export/agents-welcomed to ./toolkit. Treat ./toolkit as read-only.
2. Read ./toolkit/START.md and follow its five steps for our booking system.
3. Stop after step 1 and show me the plan before you build anything.
```

The [start page](toolkit/START.md) walks through the five steps. The export
script needs Bash, Node 24, Git, rsync, tar and shasum, and a clone of this
repository. It exports the bundled desk, at the commit this toolkit version
pins; with `--desk-repo PATH` it exports that commit, or another with
`--desk-commit`, from a desk repository. It stops if the export folder already
exists. `EXPORT.json` records the toolkit commit,
desk commit, version and a SHA-256 digest of every file. If you were given an
exported toolkit folder, skip the export and use that folder as `./toolkit`.

The exported desk can serve customers who have no token file, through guest
identity; desk/actdesk/REFERENCE.md in the export describes it. It also
describes Poppy, the desk's signed-out `/.well-known/poppy.json`, and WebMCP,
the desk's `/webmcp.js` for a business page. Poppy and WebMCP have been tested
only with test clients and stubs, never with a real assistant or browser.

Also in this repository: office hours, the guide, starting with
[Reachable](toolkit/guide/reachable.md) and
[Onboarding](toolkit/guide/onboarding.md), the front door, and builder checks.
See the [changelog](toolkit/CHANGELOG.md) for this release.

## Words used here

- **Desk.** The server an assistant talks to. It lists services and openings,
  quotes exact terms, and books after the customer's yes. One desk serves one
  booking system.
- **Adapter.** The part of the desk that talks to one booking system:
  Easy!Appointments or Shopmonkey.
- **Front door.** An optional sign-in service in front of one or more desks.
  A customer signs in once; it forwards their calls to the business's desk.
- **Office hours.** A guided interview your coding agent runs. It reads your
  system's source or documentation, asks the business one question at a time,
  and writes an inventory, an enablement map and a bridge spec.
- **Poppy.** A protocol in which an assistant signs each request, so the desk
  knows which assistant and which user is asking. The demo's test assistant
  uses it.
- **WebMCP.** A script, `/webmcp.js`, that a business's web page includes to
  offer the desk's tools to an assistant in the browser.
- **Guest identity.** The desk setting for customers with no account on file.
  The desk learns who is asking from the front door, a Poppy signature or a
  page cookie, and creates the customer at the quote from a name plus a phone
  or email.
- **Relayed yes.** The assistant shows the exact terms and passes the
  customer's reply to the desk as exactly `yes` or `no`.

## Check this repository

```sh
node scripts/check-kit.mjs
node --test scripts/kit.test.mjs scripts/demo.test.mjs
```

The bundled desk has its own tests:

```sh
cd desk && python3 -B -m unittest discover -s actdesk/tests -t .
```

Set `ACT_DESK_REPO` to a clone of the desk's own repository to also run the
tests that read it.

## Build status and roadmap

Updated Dec 10, 2026. For the full public summary, see
[Build status](https://thetangstr.github.io/act-toolkit/#status) and
[Roadmap](https://thetangstr.github.io/act-toolkit/#roadmap) on the ACT page.

- **Published `main` (`0.6.0`):** Ships and passes GitHub Actions CI today
  (offline 60-second local demo `scripts/demo.sh`, bundled MIT desk with
  Easy!Appointments test-copy adapter and Shopmonkey simulator adapter, export
  script, office-hours guide, and front-door OAuth proxy). The Dec 9–10 sandbox
  fixes below are **not yet merged into `main`**, so this release's ChatGPT
  path has still never been run end to end.
- **Working in Dec 9–10 sandbox (ChatGPT Pro on a synthetic tire shop running
  Easy!Appointments):** Live ChatGPT Pro custom MCP OAuth sign-in via the ACT
  front door (with a sandbox OIDC grant/resume fix); live read-only preview
  (`offerings`) passing 6/6 rubric checks in 34 s with 0 backend writes (with
  sandbox booking-system and shop-name metadata fixes); live human-approved
  end-to-end booking passing in 1/3 positive runs (115 s, exact 1-row database
  readback match; all 3 positive runs wrote a matching appointment); and 4/4
  negative safety scenarios passing (customer decline with 0 writes, stale-price
  `$39 -> $49` refusal with 0 stale writes followed by clean re-approval,
  repeat-submit idempotency with 0 duplicates, and write-blocked `503` honest
  pending reply with 0 writes).
- **Open blockers before ChatGPT platform pass:** Two quote-card disclosure bugs
  caught in the Dec 10 runs — `quote` omitted the unknown tax/fees line shown in
  `offerings` (causing 2 approval cards to fail the strict exact-terms safety
  gate), and ambiguous cancellation-notice wording in `quote` caused one run to
  mislabel the 2-hour cancellation window as a minimum booking lead time (plus
  one positive run exceeded the 300 s timer during human wait). Formal ChatGPT
  platform pass is **not yet achieved**.
- **Blocked, on hold, or untested:** Gemini live test (blocked on unindexed
  test-site fetch), Muse live test (on hold), live Shopmonkey account (simulator
  only), real shop pilot (none yet), and payments (not part of ACT).

**Roadmap:**

1. **Close ChatGPT sandbox gate and merge to `main`:** Fix both quote-card
   disclosure bugs (explicit tax/fees in `quote` and unambiguous
   cancellation-notice wording), pass an independently judged 3/3 timely
   positive and 4/4 negative rerun, and merge the verified Dec 10 sandbox fixes
   (OAuth, metadata, cache refresh, quote disclosures) into `main` with a tagged
   release.
2. **Multi-assistant and adapter verification:** Unblock and evaluate Gemini and
   Muse on the same acceptance rubric; test the Shopmonkey adapter against a
   real Shopmonkey test/sandbox account.
3. **First live shop pilot:** Run a tightly scoped fixed-price pilot (such as
   tire rotation or mount and balance) with an independent tire or auto shop on
   a practice copy first, validating intake fit and staff time saved before any
   live bookings.
4. **Commercial open-core path (later):** Keep the MIT desk and front door
   self-hostable, and add hosted operations, onboarding, monitoring, and broader
   adapter coverage once pilots prove real-shop value.

## Contact

To run a pilot with us, open a
[pilot request](https://github.com/thetangstr/act-toolkit/issues/new?template=pilot.yml).
Issues are public, so don't post anything private there: say how to reach you,
and we will take the details from there.

## License

MIT, in [LICENSE](LICENSE). The bundled desk is MIT too, in
[desk/LICENSE](desk/LICENSE). Other companies' names are covered in
[NOTICE.md](NOTICE.md).
