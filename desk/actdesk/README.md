# Running the booking desk

Run one desk per booking system. The state folder holds the local approval and
write journal. Easy!Appointments desk instances on the same host serialize
native checks, writes, and read-back by booking-system URL.

Start the desk with `python3 -m actdesk --settings /path/to/desk.json` from an
environment where `actdesk` is importable. The supplied `START.sh` sets
`PYTHONPATH` from `TOOLKIT` and runs the same module with the adjacent settings.

Use `{"env":"DESK_NAME","default":"Example Studio"}` in place of any string value,
including values in objects and lists. The desk reads the environment at
startup. Omit `default` to require the variable. Use paths relative to the
settings file for `state_dir`, the bearer-file `identity.path`, and the
adapter's `rate_limit.shared_file`. Absolute paths also work. The desk imports
local adapter and extension modules from that folder.

The default `customers: "existing_only"` requires a native customer record.
With `customers: "create"`, quoting can enroll customers. Declining never does.

The extension view is a convention. Extensions run unsandboxed as the operator's
own code and must not write. The registration function receives only `offerings`,
`availability`, `my_bookings`, `status`, and `quote`.
Customers approve booking actions through the built-in confirm tool.
Extension tools can include an optional `annotations` object in their
registration entries. Omit it to publish the tool without annotations.

Set `staff_names` in desk settings to map staff IDs to customer-facing names
when the adapter does not supply names with its services.

Guest identity, Poppy, WebMCP and more check options: REFERENCE.md here.

## Tool results

The MCP result includes the same payload in `structuredContent` and as JSON in
`content[0].text`. Dates use `YYYY-MM-DD` and start times include a UTC offset.
Use `approval_id` from a quote only after presenting its `ask` and exact terms.
If the platform supplies a retry key, put it under the configured
`request_id_meta_key` in the tool call's `_meta`.

A service has `id`, `name`, `minutes`, `price_cents`, `currency`, `staff` (IDs)
and optionally `staff_names` (names keyed by ID). The integer `price_cents` is
in minor units with two decimal places. A slot has `service`, `staff` and
`start`. A booking adds `reference`, `end`, `customer` and `live`. Quote `terms`
include `kind`, `service_name`, `start`, `start_local`, `end_local`, `zone`,
`minutes`, `party`, `currency`, `total_cents`, `due_now_cents`, `payment_text`,
`cancellation_rule`, `notice_minutes`, `staff`, `staff_names`,
`approval_minutes`, and `extra`. Changes and cancellations also include
`previous` with the original `reference`, `service`, `staff`, `start` and `end`.
Customer-facing quote and confirmation text uses currency symbols such as
`$95.00`, `€95.00`, `£95.00` and `CA$95.00`, or a code after the amount,
as in `95.00 XYZ`. Structured amounts are in cents with a currency code.

| Tool | MCP annotations (in addition to `openWorldHint: false`) | Arguments | Result fields and examples |
| --- | --- | --- | --- |
| `offerings` | `readOnlyHint: true` | None | `business_name`, `rules_text`, `payment_text`, `services`. Example `{"business_name":"Example Studio","rules_text":"24 hours’ notice.","payment_text":"Pay at the visit.","services":[]}` |
| `availability` | `readOnlyHint: true` | `service`, `day_from`, `day_to` (inclusive, up to seven dates), optional `staff`. Use catalog IDs or exact names (case-insensitive). | `slots` (each adds `staff_name`). Example `{"slots":[{"service":"1","staff":"2","start":"2027-02-10T10:00:00-06:00","staff_name":"Alex"}]}`. Unknown or ambiguous selectors return `invalid_service` or `invalid_staff` and list the valid choices. |
| `my_bookings` | `readOnlyHint: true` | None | `bookings` (live bookings owned by this customer). Each entry adds `booking_id`, equal to `reference`. Example excerpt `{"bookings":[{"reference":"5","booking_id":"5"}]}`. An empty list returns `{"bookings":[]}`. |
| `quote` | `readOnlyHint: true` by default. In `create` mode, `readOnlyHint: false`, `destructiveHint: false` | Optional `kind` (`book` by default, `change`, or `cancel`) and `staff`. Supply `service` and `start` for booking, `reference` and `start` for change, or `reference` for cancellation. Cancellation ignores `staff`. Use catalog IDs or exact names (case-insensitive) for `service` and `staff`. Booking accepts optional `party` (default 1). | Success has `terms`, `fingerprint`, `approval_id`, `ask`, `operation`, `at_most_once`. Example excerpt `{"approval_id":"Q1","ask":"Book Consult on Wednesday? $95.00. Please say yes to confirm."}`.<br>`{"status":"refused","reason":"slot_taken"}` (may include `message` or `retry_after`).<br>`{"status":"party_unavailable"}`<br>Unknown or ambiguous selectors return `invalid_service` or `invalid_staff` and list the valid choices. |
| `confirm` | `readOnlyHint: false`, `destructiveHint: true`, `idempotentHint: true` | `approval_id`, `answer` (exactly `yes` or `no`), optional `approved_by` | Every result, including a replay, has `status`, `reference`, `booking_id` and `message`. For a pending result, `booking_id` is null. A slot-only match can still appear in `reference` for staff review. For other statuses, a known native reference appears in both fields and is labelled as a booking ID in the message. Reusing a request key on a new quote reports the earlier outcome and says the new quote was not booked. Other fields vary by status.<br>`{"status":"booked","reference":"5","booking_id":"5","references":["5"],"summary":"Booked Consult.","message":"Booked Consult. The total is $95.00. Your booking ID 5."}` (one reference per booked party member).<br>`{"status":"changed","reference":"5","booking_id":"5","summary":"Changed Consult.","message":"Changed Consult. The total is $95.00. Your booking ID 5."}`<br>`{"status":"cancelled","reference":"5","booking_id":"5","summary":"Cancelled Consult.","message":"Cancelled Consult. Your booking ID 5."}`<br>`{"status":"declined","reference":null,"booking_id":null,"message":"No booking reference is available."}`<br>`{"status":"refused","reason":"busy","retry_after":1,"reference":null,"booking_id":null,"message":"The booking system is busy. Try again in 1 s."}` (optional `retry_after` in seconds and replacement `quote`).<br>`{"status":"pending","reference":null,"booking_id":null,"message":"The booking system has not confirmed the result yet. Please check again."}`<br>`{"status":"pending","reference":"5","booking_id":null,"message":"Staff should check whether booking ID 5 matches."}` (an existing booking matches the slot and needs staff review).<br>`{"status":"terms_changed","reference":null,"booking_id":null,"message":"No booking reference is available."}`<br>`{"status":"refused","reason":"quote_expired","reference":null,"booking_id":null,"message":"No booking reference is available."}`<br>`{"status":"not_booked","reference":null,"booking_id":null,"message":"The booking system could not confirm this request. Check your bookings before trying again."}` (these three statuses can include `quote`).<br>`{"status":"party_unavailable","reference":null,"booking_id":null,"message":"No booking reference is available."}`<br>`{"status":"clash","reference":null,"booking_id":null,"message":"No booking reference is available."}` (native read-back disagrees with the approved action).<br>`{"status":"cancel_unverified","reference":"5","booking_id":"5","message":"Your booking ID 5."}` (the desk could not verify the time was freed). |
| `status` | `readOnlyHint: true` | `reference` | Always includes `status`, `reference`, `booking_id` (equal to `reference`) and `message`. For a live booking, includes `booking`. For a verified desk cancellation, `cancelled_at` is the UTC Unix timestamp in seconds when the desk recorded the receipt. The receipt is available to the owner.<br>`{"status":"booked","reference":"5","booking_id":"5","message":"Your booking ID 5.","booking":{"reference":"5","service":"1","staff":"2","start":"2027-02-10T10:00:00-06:00","end":"2027-02-10T10:30:00-06:00","customer":"3","live":true}}`<br>`{"status":"cancelled","reference":"5","booking_id":"5","cancelled_at":1802000000,"message":"Your booking ID 5."}`<br>`{"status":"refused","reason":"not_yours","reference":null,"booking_id":null,"message":"No booking reference is available."}` (may include `retry_after` for a busy system). |

## Run the booking check

With two distinct test customers and a disposable copy of the booking system,
run the check with the running desk's settings.

```sh
python3 -B -m actdesk.check --settings /path/to/desk.json
```

The check uses the desk's address, bearer-file customer map, adapter, time zone,
notice period, and request metadata key. Use `--mcp URL` for a different URL or
when the desk binds to port zero. Use `--tokens FILE` for a different bearer-file
customer map. Without a metadata key the retry journey replays the same approval.
The desk, `actdesk.check`, and `actdesk.adaptertest` resolve local adapter modules
from the folder containing the settings file the command receives.

Put checker options in `adapter.settings.check`. Set `late_slot` to a native
`{service, staff, start}` slot inside the notice period if the system hides short
notice times from availability. The check makes and cleans up native test
bookings. `mcp_timeout_seconds` defaults to 60 seconds of network inactivity.
The desk sends event-stream keepalives for tool calls with a progress token.
The check follows the desk's retry delay on busy reads for up to one native
request window.
