# Shopmonkey adapter

Use `actdesk.adapters.shopmonkey:Shopmonkey`. It was built from Shopmonkey's
public v3 API reference alone. **It has never run against the real Shopmonkey
API**: there was no key, and no account was created. Every test runs against
the loopback fake in `actdesk/testing/shopmonkey_fake.py`, which copies the
documented request and response shapes. Before a shop relies on it, run
`actdesk.adaptertest` and `actdesk.check` against a test location with a real key.

## Setup

An admin creates the key in Shopmonkey under Settings > Integration > API Keys.
The key carries that admin's permissions. Put it in an environment variable and
give the adapter the variable's **name** only:

```json
{
  "token_env": "ACTDESK_SHOPMONKEY_TOKEN",
  "zone": "America/Chicago",
  "bays": 2,
  "hours": {"mon": ["08:00", "17:30"], "tue": ["08:00", "17:30"], "sat": ["09:00", "13:00"]},
  "slot_minutes": 30,
  "service_minutes": {"<canned service id>": 60, "<another id>": 90},
  "lock_file": "/var/lib/actdesk/shopmonkey-write.lock"
}
```

| Setting | Meaning |
| --- | --- |
| `token_env` | Required. The name of the environment variable that holds the API key. |
| `zone` | Required. The shop's IANA time zone. |
| `hours` | Required. Opening and closing time per weekday (`mon` … `sun`). A missing day is closed. |
| `service_minutes` | Required. Which canned services to offer, and how long each one holds a bay. |
| `bays` | Number of bays that can take an appointment at once. Default 1. |
| `slot_minutes` | Spacing of start times. Default 30. |
| `location_id` | Only count and show appointments at this location. Read the gaps below first. |
| `currency` | Default `USD`. Shopmonkey's canned services carry no currency. |
| `color` | Calendar colour for desk bookings. Create requires one. Default `blue`. |
| `cancellation_note` | Text written to `cancellationNote` on cancel. |
| `timeout_seconds` | HTTP timeout per request. Default 15. |
| `lock_file` | The write lock's file (see below). **Set it explicitly**, to the same path for every desk on this host that writes to the same Shopmonkey account. The default is a file in the temp folder, named from the base URL and `location_id`, so desks with a different `TMPDIR` or `location_id` would not share it. |
| `lock_wait_seconds` | How long a desk waits for the write lock before answering `busy`. Default 10. |
| `marker_search_pages` | Most search pages (100 rows each) that marker recovery, and the phone search, read. Default 10. |
| `base_url` | Default `https://api.shopmonkey.cloud`. HTTPS is required outside `127.0.0.1` and `::1`. |

```sh
python3 -m actdesk.adaptertest --adapter actdesk.adapters.shopmonkey:Shopmonkey \
  --settings adapter.json --customer-email test.customer@example.test --zone America/Chicago
```

The `adaptertest` run creates, moves and cancels appointments. Run it only against a test location.

## How it maps

- **Services** are canned services from `GET /v3/canned_service`. A canned service is offered only if
  it is in `service_minutes`, `bookable` is true, it is not `deleted`, and `totalCents` is an integer.
  The price is `totalCents`. Shopmonkey computes this total, and the docs don't say whether it includes tax.
  The catalog is cached for 60 seconds for availability and read fresh for `services()`, book and move.
- **Staff are bays**: `bay-1` to `bay-N`, shown as "Bay 1" and so on. Shopmonkey has no bay resource.
- **Customers** are found with `POST /v3/customer/email/search`, or with
  `POST /v3/customer/phone_number/search` when there is no email. The phone search pages with `limit` and
  `skip` while `meta.hasMore` is true, reading at most `marker_search_pages` pages; running out first matches
  no one (`ambiguous_customer`). Whether the real search pages is unverified. The adapter then checks for an exact
  match: email ignoring case, or phone digits. Deleted customers are skipped. **If more than one customer
  matches**, the adapter binds none of them and raises `ambiguous_customer`, which the desk answers as
  `customer_not_found` ("please contact the business"). Shopmonkey allows two customers with the same
  email or phone, and households share landlines, so picking the first match could show one person
  another's appointments. Staff fix it by merging or correcting the records in Shopmonkey.
- **Phone format.** The phone search sends the number exactly as the desk received it (for example
  `+15550100001`). The docs state no format and give no example, so this assumes Shopmonkey matches the
  stored number as written. A number stored as `(555) 010-0001` may not be found. Store numbers in the
  same format the desk receives, E.164 for most assistants, or give customers an email. New customers are created
  with `POST /v3/customer` as `customerType: "Customer"`. At confirm, `GET /v3/customer/:id` checks that the
  bound customer still has that contact.
- **Vehicles.** When the customer has exactly one vehicle (`GET /v3/customer/:id/vehicle`), a booking
  attaches it as `vehicleId`. If the lookup fails, the booking goes ahead without a vehicle.
- **Appointment search** always sends `where.includeUnassigned: true`. Desk bookings have no
  technician, and the docs list this filter without saying whether unassigned appointments are left out
  by default. Without it, availability, the recheck, marker recovery and the customer's list could all
  miss the desk's own appointments.
- **Book** sends `POST /v3/appointment` with `name` (the service name), `color`, `customerId`,
  `startDate`, `endDate`, optional `vehicleId`, and a `note`. The note's first line is the desk's
  marker. It is followed by `act-bay: bay-N` and `act-service: <id>`.
- **Move** sends `PUT /v3/appointment/:id` with the new times, service name and tags. It keeps the
  rest of the note, including the marker.
- **Cancel** sends `PUT /v3/appointment/:id` with `cancellationNote`. **It does not delete the appointment.**
  The docs describe `cancellationNote` as set "if the appointment was canceled". It is the only documented
  cancelled state. `DELETE /v3/appointment/:id` returns only `{"success": true}`. The appointment schema has
  no `deleted` or `deletedDate` field, unlike Customer, Vehicle and Canned Service. Nothing says a deleted
  appointment stays on record, so the adapter uses the note. An appointment with a non-empty
  `cancellationNote` is not live and takes no bay.
- **find_by_marker** pages `POST /v3/appointment/search` from yesterday on and compares the note's first
  line exactly. Search can't filter on notes. It reads at most `marker_search_pages` pages. If it runs out
  before the last page, it raises `unavailable`, so the desk keeps the booking pending for staff instead
  of treating it as never made.
- **Dates.** A start or end without a UTC offset, or one that isn't a date, raises `unavailable`. An
  appointment with no `endDate` (all-day rows may have none) blocks one `slot_minutes` from its start, and
  the desk shows that as its end.

### What shop owners see after a cancel

- **A desk cancel stays on the calendar.** The adapter only writes `cancellationNote`, and the docs don't
  say whether Shopmonkey's calendar hides or greys out appointments that have one. Expect it to stay
  visible in its slot, with the note "Cancelled by the customer through the booking desk." (or your
  `cancellation_note`). The desk treats it as cancelled and offers that bay again. Don't book over it by
  hand without reading the note, and don't delete it if you want the history.
- **To cancel from Shopmonkey so the desk frees the time,** write a cancellation note on the appointment
  (or delete it). **Setting `confirmationStatus` to Declined alone does not free the bay**: the desk only
  reads `cancellationNote`, so a declined appointment without a note still blocks its time.
- **Clearing the note** makes the appointment live again, and it blocks its bay again.
- **Errors.** 404 maps to `not_found`. 400, 401 and 403 map to `rejected`. 408, 5xx, timeouts, dropped
  replies and bodies without `success: true` map to `unavailable`, which means the outcome is unknown.
  429 maps to `busy`, using the documented `Retry-After` header, or 60 seconds if the header is missing.

## Assumptions

1. **Availability is derived, not read.** Shopmonkey documents no availability, bay or opening-hours
   endpoint. (Location has only `PUT /v3/location/:id`, and its body has no hours.) Open times come from
   the configured `hours`, `bays` and `slot_minutes`, minus every live appointment that
   `POST /v3/appointment/search` returns for the day. A start is open on a bay when two things hold:
   no appointment tagged with that bay overlaps it, and fewer than `bays` appointments overlap at any
   moment of the service. An appointment made in Shopmonkey's own calendar has no bay tag, so it takes
   one bay of capacity without naming one. **The settings must match how the shop really works.**
   Holidays, breaks and technician schedules are not modelled.
2. Dates are ISO 8601. The adapter writes UTC (`…T15:00:00.000Z`). The docs show only the
   placeholder `"startDate"`.
3. Search `where.startDate` and `where.endDate` bounds (`gte`, `lte`) are inclusive. Pages are read
   with `limit` 100 and `skip` until `meta.hasMore` is false.
4. A customer created through the API with `emails`/`phoneNumbers` items of `{email|number, primary}`
   round-trips. The request item shape is listed only as "array". This shape is the documented response item.
5. A 429 means the request was not processed.

## Double booking and the race window

Shopmonkey accepts overlapping appointments, and the fake does too (test
`test_raw_api_accepts_overlap_but_adapter_refuses_a_taken_slot`). The protection works like this:

- the desk rechecks the slot after the customer's yes;
- the adapter rechecks availability again inside `book` and `move`;
- both run under `confirm_scope`, an `fcntl` lock on `lock_file`.

A second desk process on the same host waits up to `lock_wait_seconds`, then gets `busy`.

**The race window is real.** The lock covers only desk processes on one host that share the lock file.
Shopmonkey's own calendar, its online scheduler, other integrations (such as a phone agent) and a desk on
another machine can all write between the adapter's search and its `POST` or `PUT`. Nothing in the API
can make that check and write atomic. The adapter makes the availability search its last read before the
write: `book` looks up the vehicle first, then reads the catalog, searches, and creates. The window runs
from the moment Shopmonkey answers that search to the moment it stores the create: one HTTPS round trip
plus the time to compute the slot, usually under a second. A search that needs more than one page widens
it by one round trip per extra page. Shopmonkey reports no conflict afterwards. The desk's read-back confirms its
own appointment but cannot see a newer overlapping one. Such a double booking shows up only in the shop's
calendar. Run one desk per Shopmonkey location.

## Known gaps

- Never run against the real API. Field names, date formats, pagination and error bodies follow the
  docs only.
- **Location.** The appointment create body has no `locationId`. The docs don't say which location a
  new appointment gets. With `location_id` set, a desk booking that Shopmonkey files under another
  location becomes invisible to the adapter. Leave `location_id` unset until a test write shows which
  location new appointments get.
- **Recurring appointments.** If search returns only the parent of a recurring series, its later
  occurrences don't block bays.
- **All-day appointments.** `allDay` has no description in the docs. The adapter ignores the flag and
  uses `startDate` and `endDate`. If an all-day appointment has no `endDate`, it blocks only one
  `slot_minutes` from its start, not the whole day. The fake returns rows without an `endDate` even when
  search filters on `endDate`; the real API might leave them out, and then they block nothing.
- **`confirmationStatus`** (Confirmed, Declined, NoResponse) is not read. A declined appointment still
  takes a bay until it has a cancellation note.
- **Notifications.** `sendConfirmation`, `sendReminder`, `useSMS` and `useEmail` are not sent, and
  Shopmonkey's defaults for them are not documented. Shopmonkey may text or email the customer as well
  as the desk.
- **Price.** The quote uses the canned service's `totalCents`. The repair order the shop builds later
  can differ, for example when tire sizes vary. Shopmonkey has no test-price hook, so `actdesk.check`
  skips the price-change journey.
- **Outside appointments.** An appointment named exactly like an offered canned service is matched to
  that service. Any other has service `""`, and the desk cannot change it. Staff edits that remove the
  note's first line break marker recovery.
- **Rate limits.** The overview documents the headers but not the numbers: a 429 carries `Retry-After`,
  and responses carry `X-RateLimit-Limit-Minute` and `X-RateLimit-Remaining-Minute` (a rolling 60-second
  window). The limits themselves are not published ("reach out to support"). The adapter reads only
  `Retry-After`. There is no shared request budget like the Easy!Appointments adapter's. Only marker
  recovery is capped, by `marker_search_pages`.
- Orders, technicians (`technicianIds`), labor and inventory are not used.

## Sources

All pages were read on 2026-12-07. The resource pages say they were generated on 2026-11-20.

- Overview, base URL, auth, rate limits (`Retry-After`, `X-RateLimit-*-Minute`), errors: https://shopmonkey.dev/overview
- Appointment (find, list, search with `where.includeUnassigned`, update, create, delete; `allDay`,
  `confirmationStatus`): https://shopmonkey.dev/resources/appointment
- Customer (email and phone search, create, find, vehicles): https://shopmonkey.dev/resources/customer
- Vehicle (find customer vehicles, create, link): https://shopmonkey.dev/resources/vehicle
- Canned service (list, find; `bookable`, `totalCents`, `labors`): https://shopmonkey.dev/resources/canned_service
- Inventory labor (read, not used): https://shopmonkey.dev/resources/inventory_labor
- Location (update only): https://shopmonkey.dev/resources/location
- No conflict check on create (secondary source, read 2026-12-07 by the research report
  `R-tire-and-directories.md`, not reread for this adapter): https://elevenlabs.io/docs/hi/reception-ai/integrations/shopmonkey.
  Shopmonkey's own docs list no conflict error for create or update.
