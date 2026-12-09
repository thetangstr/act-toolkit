# Easy!Appointments 1.6.1 adapter

## Configure the adapter

Set `adapter.module` to `actdesk.adapters.easy_appointments:EasyAppointments`.
In `adapter.settings`, set `url_env` and `token_env` to the environment
variable names assigned to the installation root URL and API bearer token.
Use HTTPS outside `127.0.0.1` and `::1`. Set `loopback_only` to true to
require one of those two hosts. Set `zone` to the business IANA time zone.
The per-attempt HTTP timeout defaults to 15 seconds.

Use existing native customers with exact email addresses. The adapter trims
whitespace and matches email without regard to case. Use the desk's default
`customers: "existing_only"` for pre-enrolled customers. The booking check
needs two distinct native customers. Run one desk per booking system.

## Behaviours to quote in the plan

- Only public services and their assigned staff are offered.
- The adapter converts provider-local openings to the business time zone.
  Openings are keyed by date, provider and service. Desk slots stay
  exclusive even when a native service can hold more than one attendee.
- Only Booked rows count as live bookings. Booked, Confirmed, Rescheduled,
  Cancelled and Draft can all occupy a native slot.
- Cancellation deletes the native appointment and frees the slot. The
  desk's cancellation receipt is scoped to the customer who owned it.
- The desk applies its configured notice period to change and cancellation.
  Easy!Appointments' customer manage page applies its own booking lead time.
  Authenticated native writes can bypass that lead time.
- A move may overlap its own old time. Holidays, work hours and other
  bookings still apply. Native blocked times use provider-local wall time.
- The adapter checks availability before a write and the desk reads back
  the result. A booking-page or staff write can still race the desk because
  the native write API accepts overlaps.
- Easy!Appointments can send its own booking notices. Check its customer and
  staff mail settings on the disposable installation before exercising writes.

## Budget and retries

By default the desk and both builder checks share 90 native calls in a
rolling 122-second window per installation URL on one host. The native
limit is 100 requests per client IP per 120 seconds. Use the same budget
settings and temporary directory for all three processes, or set the same
absolute `rate_limit.shared_file` path on a local filesystem. To configure
a lower budget, set `rate_limit.requests` and `rate_limit.seconds` to values
within the native limit and leave capacity for other clients.

Reads can wait up to 10 seconds and return `busy` with `retry_after` when
the budget runs out. A confirmation can wait for one native window plus
10 seconds for capacity. A short numeric native `Retry-After` of up to
10 seconds allows one retry within the tool's wait deadline. Let that
delay elapse before repeating a busy read. Run write checks one at a time.

If the desk had to stop before sending the write, retry the same approval.
After a lost or timed-out reply, keep the same approval for reconciliation
and treat the outcome as pending. The desk waits at least 120 seconds or
twice the HTTP timeout, whichever is longer, before it can offer a fresh
quote. A matching live booking or failed native lookup can keep it pending.
Request staff verification if the desk calls for it. Keep the appointment
notes intact so the desk can find its request marker.

Use the start page's contract and desk checks on a disposable installation.
Keep the business zone and budget settings consistent across the checks.
Record the native appointment references, cleanup and any skipped journeys.

## For maintainers

### Rate accounting, caching and locking

Easy!Appointments expires its request counter after the whole-second
deadline. The extra two seconds in the local window cover that boundary.
The adapter reserves two ninths of the configured limit for confirmations,
rounded down with a minimum of one request. This leaves 70 browsing
requests by default and none with a one-request budget. An upstream 429
without a usable retry header returns `unavailable`.

An `fcntl` lock protects the URL-hashed file of monotonic request timestamps.
Keep the file in place while adapters run. A separate URL-keyed lock in the
same directory covers confirmation identity, final checks, the native
write and read-back. A contender that waits 10 seconds for that lock gets
`busy` with the approval still open.

Browsing caches the catalog, provider details, policy and full availability
results for 60 seconds. Native write attempts invalidate availability.
Confirmation reads fresh catalog, provider, policy and appointment data,
shares reads within the call when possible, and checks the bound native
customer's email once. A stale customer binding clears for a fresh quote.

These counts are from MCP and a fake Easy!Appointments API with two
providers, matching zones, one page per collection and warm caches unless
specified. The book quote uses a cached week.

| Tool call | Merge 3 | Core 5 | Core 6 |
| --- | ---: | ---: | ---: |
| Offerings, cold | 3 | 2 | 2 |
| Availability, seven days | 15 | 14 | 14 |
| Availability, same week again | 15 | 0 | 0 |
| Availability, request 31 days | 63 | 14 | 14 |
| My bookings, first lookup / cached identity | 2 / 2 | 2 / 1 | 2 / 1 |
| Status, cached identity | 2 | 1 | 1 |
| Quote / confirm book | 4 / 7 | 0 / 4 | 0 / 6 |
| Quote / confirm change, same day | 10 / 18 | 7 / 9 | 7 / 13 |
| Quote / confirm change, other day | 6 / 10 | 3 / 5 | 3 / 7 |
| Quote / confirm cancel | 3 / 6 | 1 / 5 | 1 / 7 |

### Native scheduling and recovery details

- Availability calls are per provider-local date. A business date can
  span two of them. A later native opening can prove that an overlapping
  earlier interval ends before a restored start, allowing an upper date
  bound on the appointments and blocked-period queries. Shared capacity
  and days without that proof keep the full scan. In 1.6.1 the native
  unavailabilities endpoint ignores date bounds.
- Moves add back only time covered by the ignored appointment. The provider
  editor stores exceptions as `startDate`, `endDate`, `startTime`, `endTime`
  and `breaks`, with null times on days off. The adapter looks them up by
  provider and date. The blocked-period editor stores unzoned wall time
  which the availability model compares with the provider schedule.
- Customer-booking pages are filtered by customer ID. A booking whose
  provider was deleted can return an empty staff ID. Test
  `test_customer_bookings_pages_filters_and_keeps_deleted_provider`
  covers this along with paging and status filtering.
- The desk checkpoints send time after waiting for capacity and before
  dispatch. Native HTTP 408 and dropped responses can leave the outcome
  unknown. A missing marker doesn't settle the result if there is a live
  booking with matching customer, start and service, even if staff changed.
  Failed lookups remain pending. The desk asks staff to verify after
  600 seconds of unresolved lookup failures. The automatic wait cannot
  bound a native commit because socket read timeouts and PHP execution
  limits do not bound database waits.
- In the pinned 1.6.1 server, `Appointments_api_v1::index` routes `q` to
  `Appointments_model::search`, which searches `appointments.notes` with
  LIKE. The adapter checks exact equality on the returned rows.
- Synthetic live maintainer runs exercised native overlaps, note lookup
  beyond 250 rows, loss of a write reply, timezone offsets, slot exclusivity,
  provider exceptions, status filtering, and DELETE slot release. With a
  1,440-minute lead time, the native customer page refused changes and
  cancellation at 23 hours and allowed them at 25 hours. REST accepted
  both. The maintainer test bed disables customer and provider mail.

See the [REST API reference](https://easyappointments.org/documentation/rest-api/)
and [scheduling rules](https://easyappointments.org/documentation/initial-configuration/).
