# Easy!Appointments 1.6.1 adapter

Use `actdesk.adapters.easy_appointments:EasyAppointments` with JSON settings.
Set `url_env` and `token_env` to the names of the URL and bearer-token
environment variables. The URL points to the installation root and must use
HTTPS outside `127.0.0.1` and `::1`. Set `loopback_only` to true to require
one of those two hosts. Set `zone` to the business IANA time zone.
`timeout_seconds` sets the HTTP timeout per attempt and defaults to 15.
Use `"rate_limit": {"requests": 90, "seconds": 120, "shared_file": "/path/to/window"}`
to set the request budget and optionally choose its shared file.

Run the contract check on a disposable installation with an existing test
customer. It creates, moves and deletes bookings. The optional `--zone`
sets the business date boundaries for the checks and defaults to the zone
in settings.

```sh
python3 -m actdesk.adaptertest \
  --adapter actdesk.adapters.easy_appointments:EasyAppointments \
  --settings adapter.json --customer-email jordan.customer@example.test \
  --zone America/Chicago
```

## Request budget

The desk, `actdesk.check`, and `actdesk.adaptertest` on one machine share
**90 requests in a rolling 122 seconds** per base URL by default. Easy!Appointments
1.6.1 allows 100 requests per client IP per 120 seconds and expires its counter
after the whole-second deadline. A single 122-second local window covers that
boundary. Desk reads can use 70 requests by default. The budget reserves
two ninths of any configured limit for confirmation, rounded down with a
minimum of one request. A one-request budget therefore has no browsing capacity.
Each read tool shares a 10-second budget-wait deadline and returns `busy`
with a retry delay if capacity is still unavailable. A confirmation can wait
for budget within one native window plus 10 seconds from tool entry. A numeric
upstream `Retry-After` of at most 10 seconds allows one retry within the tool's
wait deadline. A 429 without that header reports `unavailable`.

The budget stores monotonic timestamps in a URL-hashed temporary file under
an `fcntl` lock. Keep the file in place while adapters are running. Use the
same settings and temporary directory across processes, or set the same
absolute `shared_file` on a local filesystem. Use rate settings that respect
the upstream limit. A separate URL-keyed `fcntl` lock in the budget file's
directory covers confirmation's identity check, final checks, native write,
and read-back. A contender that cannot acquire it within 10 seconds receives
`busy` while its approval remains open. Run one desk per booking system.

Browsing caches the catalog, provider details, scheduling policy and whole
availability results for 60 seconds. Native write attempts invalidate cached
availability. Confirmation reads the catalog, providers, scheduling policy
and affected appointment fresh, sharing reads within the call where possible.
It reads the appointment again after the write. Confirmation checks the
stored native customer's email once. A deleted or changed customer clears
the stale binding so a fresh quote can resolve the current identity.

These per-tool counts were measured through MCP against a fake
Easy!Appointments API with two providers and matching time zones. Counts
use one page per collection and warm caches unless marked otherwise.
The week is already cached for the book quote. Browsing has warm native schedule
settings for the same-day change. Core 6 confirmation reads them fresh.

| Tool call | Merge 3 | Core 5 | Core 6 |
| --- | ---: | ---: | ---: |
| Offerings, cold | 3 | 2 | 2 |
| Availability, seven days | 15 | 14 | 14 |
| Availability, same week again | 15 | 0 | 0 |
| Availability, request 31 days | 63 | 14 | 14 |
| My bookings, first identity lookup | 2 | 2 | 2 |
| My bookings, cached identity | 2 | 1 | 1 |
| Status, cached identity | 2 | 1 | 1 |
| Quote book | 4 | 0 | 0 |
| Confirm book | 7 | 4 | 6 |
| Quote / confirm change, same day | 10 / 18 | 7 / 9 | 7 / 13 |
| Quote / confirm change, other day | 6 / 10 | 3 / 5 | 3 / 7 |
| Quote / confirm cancel | 3 / 6 | 1 / 5 | 1 / 7 |

Availability sends one request per provider-local date. A business date can
span two provider dates. The adapter sorts day scans by descending end and
stops at the requested day. It adds `till=<day+1>` for appointments and
blocked periods when a later native opening proves that a longer interval
cannot cover a restored start. Shared-capacity bookings and days without
this proof retain the full overlap scan. The 1.6.1 unavailabilities endpoint
ignores date bounds, so its scan also retains the overlap check.

## Verified behavior

- **Private services are hidden.** Only public services and their assigned
  staff are offered. Test `test_private_services_are_hidden_from_catalog_and_availability`
  in [test_easy_appointments.py](../tests/test_easy_appointments.py).
- **Customers need an email address.** The adapter trims whitespace and
  checks for a case-insensitive exact address after the API search. Test
  `test_create_customer_and_exact_email_lookup` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py).
- **Booked, Confirmed, Rescheduled, Cancelled and Draft each occupy a slot**
  at one-attendee capacity. Only **Booked** is live, including past Booked
  rows. The desk filters by time. Customer booking results are also filtered
  by customer ID, and a row for a deleted provider can still be returned with
  an empty staff ID. Tests `test_all_configured_statuses_block_but_only_booked_is_live`
  and `test_customer_bookings_pages_filters_and_keeps_deleted_provider` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py)
  and [test_easy_appointments.py](../tests/test_easy_appointments.py), respectively.
- **DELETE frees the slot.** Cancellation deletes the appointment. Test
  `test_delete_frees_slot_and_removes_booking` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py).
- **Availability is keyed by date, provider and service.** Easy!Appointments
  returns provider-local hours. The adapter converts them to the business time
  zone. For multi-attendee services it removes starts overlapping other
  reservations to keep each desk slot exclusive. Tests
  `test_availability_is_keyed_by_date_provider_and_service`,
  `test_provider_zone_differs_from_business_zone` and
  `test_adapter_slot_stays_exclusive_when_service_has_capacity` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py).
- **REST POST and PUT accept overlapping appointments.** A race between two
  writers outside the desk can double-book. The desk lock covers its own
  writes across processes on the same host. The adapter checks availability before writing, so a staff or
  booking-page write can still take the slot between the check and the write.
  The desk reads back each write.
  Tests `test_raw_api_accepts_overlapping_writes` and
  `test_adapter_refuses_conflicting_book` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py).
- **The customer manage page applies the booking lead time to both change and
  cancel.** With `book_advance_timeout=1440`, it locks the page before a
  booking 23 hours away and offers the controls for one 25 hours away.
  Authenticated REST PUT and DELETE succeed on both sides of that cutoff.
  The desk core enforces the cutoff for its customer changes and cancellations.
  Test `test_24_hour_cutoff_for_customer_pages_and_rest_writes` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py).
- **A move can overlap its own old time.** The adapter joins the ignored
  appointment's interval to the intervals covered by Easy!Appointments'
  available starts. Only the ignored booking's interval can add free time.
  Provider holidays, working hours, and other reservations still apply.
  The 1.6.1 provider editor saves a list of exceptions with `startDate`,
  `endDate`, `startTime`, `endTime` and `breaks`, with null times for days off.
  See `assets/js/components/working_plan_exceptions_modal.js` and
  `assets/js/pages/providers.js`. The adapter reads these through
  `Working_plan_exceptions_api_v1::index` filtered by provider and date.
  Tests `test_move_can_overlap_own_old_time`,
  `test_provider_holiday_has_no_slots_even_while_ignoring` and
  `test_ignoring_respects_hours_and_other_rows` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py).
- **Blocked periods store date-times with no named zone.**
  `assets/js/pages/blocked_periods.js` saves local wall-time strings without
  an offset. `Blocked_periods_model::api_encode` exposes those strings as
  stored. The pinned `Availability::get_available_periods` compares them
  to the provider's local schedule for the requested date, and the adapter
  uses that same interpretation.
- **`unavailable` means the outcome is unknown or the system is busy and
  nothing may be assumed written.** This includes HTTP 408 and 429 and
  a timeout or dropped reply. The desk checkpoints the send time after
  waiting for budget, before sending the request. If the budget is busy
  before any appointment write is sent, the same approval can be retried.
  The desk reconciles by marker and waits at least 120 seconds or twice
  the HTTP timeout, whichever is longer, before offering a fresh quote.
  A live booking for the same customer, start and service keeps the request
  pending even if its marker is missing or its provider has changed.
  The waiting period cannot bound when Easy!Appointments can commit.
  urllib times out individual socket operations, and PHP execution limits
  exclude database waits.
  Failed lookups keep the result pending. After 600 seconds of unresolved
  lookup failures the desk asks staff to check the booking system.
  Staff edits to notes break the marker. In the pinned 1.6.1 image,
  `application/controllers/api/v1/Appointments_api_v1.php::index` routes
  `q` to `application/models/Appointments_model.php::search`, which includes
  `appointments.notes` in its LIKE search. The adapter checks exact notes
  equality. Tests `test_write_lost_reply_is_unavailable_and_reconcilable`,
  `test_find_by_marker_with_more_than_250_appointments` and
  `test_error_mapping_from_stub_server` in
  [test_easy_appointments_live.py](../tests/test_easy_appointments_live.py)
  and [test_easy_appointments.py](../tests/test_easy_appointments.py).
- **Easy!Appointments owns notifications.** The REST write handlers can
  trigger notifications using the installation's customer and staff settings.
  The test bed disables customer and provider mail.
  See `Appointments_api_v1.php::notify_and_sync_appointment`
  and `Appointments_api_v1.php::destroy` in the pinned image.

The live tests use synthetic data from a fresh Easy!Appointments 1.6.1 install.
See the [REST API reference](https://easyappointments.org/documentation/rest-api/)
and the [scheduling rules](https://easyappointments.org/documentation/initial-configuration/).
