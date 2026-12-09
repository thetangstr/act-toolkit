# Build a booking desk

Goal: bookable in chat, with measured completion (step 3's check report).

## 1. Plan with the shipped adapter

If your booking system has a bundled adapter, skip the survey and use its
guide: [Easy!Appointments](../desk/actdesk/adapters/easy_appointments.md), or
[Shopmonkey](../desk/actdesk/adapters/shopmonkey.md), tried only on a simulator.
Otherwise see the builder boundary below. Use the business's requirements,
contract and authorized test settings. Quote your adapter's guide in your plan
and list your settings. Stop reading a guide at **For maintainers**. The
[README's tool table](../desk/actdesk/README.md#tool-results) covers arguments
and results. The [desk settings](../desk/actdesk/templates/desk.json) and
[launcher](../desk/actdesk/templates/START.sh) are the files to copy.

An example Easy!Appointments plan:

```text
System: Easy!Appointments 1.6.1 on the assigned test copy.
Journeys: find openings, book, change, cancel and check booking status.
Catalog: “Only public services and their assigned staff are offered.”
Time: “The adapter converts provider-local openings to the business time zone.”
Cancellation: “Cancellation deletes the native appointment and frees the slot.”
Rules: use the contract's notice and payment wording. No in-chat payment.
Settings: use the assigned port, adapter environment, business zone and workspace state.
Identity: existing customers only, with two test identities and relayed yes.
Mail: use the assigned test inbox if available. Record any unverified delivery.
Proof: run the desk check on the disposable copy and verify native references and cleanup.
```

Relayed yes: the assistant shows the customer the exact terms, then maps the
customer's reply to exactly `yes` or `no`. The desk's `confirm` takes only that
token (`enum ["yes","no"]`). If the reply is unclear, ask again instead of
calling `confirm`. Never ask the assistant for the customer's words verbatim,
and don't cap or parse them in the tool.

### Builder boundary

Don't read the desk's source beyond the adapter template, or run its
maintainer tests. Everything you need for the shipped adapter is in the files
above. Run the shipped builder checks in step 3.

If your booking system has no shipped adapter, still run the shipped desk
(`python3 -m actdesk`) and write only an adapter module. Use the
[short survey](survey/SKILL.md#short-form) to plan it, fill in the
[adapter template](../desk/actdesk/adapters/template.py), and test it with
[`actdesk.adaptertest`](#3-check-the-disposable-booking-system).
The desk is the server. Don't write your own MCP server or booking tools; add
read-only tools only through step 4. Keep your work outside the read-only
toolkit.

## 2. Configure and start the desk

Work from your business workspace with the export at `./toolkit/`. Copy the
two templates to `./desk.json` and `./START.sh`. Set the business zone,
service and staff names, notice, payment wording, and mail sender. Keep
`relayed_yes` and use the default `customers: "existing_only"` for
pre-enrolled customers. Set `request_id_meta_key` only if your assistant
platform provides a request key for retries.

Use `{"env": "NAME"}` (with an optional `"default"`) for settings from the
environment, with your assigned names. For example, replace `listen` and
`identity` in the template with:

```json
{
  "listen": {"host": "127.0.0.1", "port": {"env": "DESK_PORT"}},
  "identity": {"kind": "bearer_file", "path": {"env": "CUSTOMER_MAP"}}
}
```

desk/actdesk/REFERENCE.md covers guest identity, Poppy and WebMCP.

For SMTP, set `from` to the test sender and set `host` and `port` from the
assigned environment. Use `"smtp": null` when mail is out of scope. For
Easy!Appointments, put the assigned URL and token variable names in
`url_env` and `token_env`. If you prepare the private customer map, map each
bearer token to a record with `alias`, `name`, `email` and `phone`. Export the
assigned values in the launch shell. Keep credentials and customer data out
of the settings and handoff.

Use `"state_dir": "./state"` in `desk.json` and run `mkdir -p ./state` to
give the desk a writable folder in your workspace. Relative paths resolve
from the folder containing `desk.json`. Reuse that state for a restart of the
same installation and customer set. Use separate state for independent test
copies. If you need a temporary directory, create it inside the workspace and
give the desk and its checks the same absolute `TMPDIR`.

Start the desk on the assigned port. The launcher runs `python3 -m actdesk`.

```sh
TOOLKIT="$PWD/toolkit" sh ./START.sh
```

In another shell, set `DESK_URL` to the printed address, including `/mcp`.
Check readiness without sending customer credentials. Expect HTTP 401 from
the bearer-protected endpoint.

```sh
curl -sS --max-time 5 -o /dev/null -w '%{http_code}\n' "$DESK_URL"
```

## 3. Check the disposable booking system

Use an authorized disposable copy with bookable test times. Run the adapter
contract check for a new adapter or to verify the shipped adapter's native
behaviour. Use an existing test customer's email in `TEST_CUSTOMER_EMAIL`.
Set `DESK_ADAPTER` to the module and class from `adapter.module`, put the
equivalent adapter settings in `./adapter.json`, and supply the same
environment values used to start the desk. This check creates, moves and
deletes test appointments.

```sh
PYTHONPATH="$PWD/toolkit/desk" python3 -B -m actdesk.adaptertest \
  --adapter "$DESK_ADAPTER" --settings ./adapter.json \
  --customer-email "$TEST_CUSTOMER_EMAIL"
```

Run the desk check with the same environment as the launcher. It needs two
bearer identities mapped to distinct existing native customers, and free slots
for booking and moving. It writes and cleans up test bookings, including
direct native writes for the busy-slot, outside-booking and late-change
checks. The late-change check needs a free future slot inside the desk's
notice period. If the booking system hides it from availability, put its native
`{service, staff, start}` in `adapter.settings.check.late_slot`. Use native IDs
and an ISO date-time with offset for `start`. The check creates the appointment
at that slot itself.

Leave `adapter.settings.check.price_change` unset to skip the optional price
journey. Enable it only with a test-only `set_test_price(service, cents)` hook,
a test service and an alternate price; the check restores the price. A
lost-response injection, when an adapter supports it, is simulated. Verify
actual mail delivery separately in the test inbox.

```sh
PYTHONPATH="$PWD/toolkit/desk" python3 -B -m actdesk.check \
  --settings ./desk.json --mcp "$DESK_URL" > ./check-report.txt
```

Easy!Appointments shares one request budget across the desk and both checks.
Run the checks in sequence and follow the adapter guide's budget and retry
rules.

## 4. Add read-only tools if needed

Save this example as `./extensions.py` and set `"extensions": "extensions"`
in `desk.json`. It groups simultaneous openings for a party on one date.
Book each opening with its own quote and approval.

```python
from datetime import date


def register(desk):
    def group_availability(customer, service, day, party):
        if party < 1:
            return {"status": "refused", "reason": "invalid_party"}
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            return {"status": "refused", "reason": "invalid_date"}
        result = desk.availability(customer, service, day, day)
        if "slots" not in result:
            return result
        by_start = {}
        for slot in result["slots"]:
            by_start.setdefault(slot["start"], {})[slot["staff"]] = slot
        return {"groups": [
            {"start": start, "slots": list(providers.values())[:party]}
            for start, providers in by_start.items() if len(providers) >= party
        ]}

    return [{
        "name": "group_availability",
        "annotations": {"readOnlyHint": True},
        "description": "Find simultaneous openings for a party on one local date.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "day": {"type": "string"},
                "party": {"type": "integer", "minimum": 1},
            },
            "required": ["service", "day", "party"],
            "additionalProperties": False,
        },
        "handler": group_availability,
    }]
```

Lookup contract: each extension tool returns a JSON object, makes no writes,
and gives exact prices as `price_cents` and `currency`, or `null`. It may
read other systems. Of the desk's tools, call only `offerings`,
`availability`, `my_bookings` and `status`.

## 5. Hand it over

A plan is a handover. If your instructions ask for a pre-build handover,
send the plan, then stop and wait. After an authorized build, hand over
the launcher, settings, extensions if used, the check report and where to
verify the results in the booking system. Record failures, skips and
anything still unverified.
