# Try the desk on this computer

This page runs the desk against its own test helpers: a fake booking system
and a test assistant. Everything stays on 127.0.0.1. No key, account or model
is needed. In the toolkit repository, `scripts/demo.sh` does all of it in one
command. To build for a real business, follow [START.md](START.md) instead.

Work from a folder with the export at `./toolkit/`. You need Python 3.11 or later.

## 1. Start the fake shop

No Easy!Appointments fake ships as a command. Use the Shopmonkey fake:

```sh
export PYTHONPATH="$PWD/toolkit/desk"
export SM_TOKEN=any-test-value
python3 -m actdesk.testing.shopmonkey_fake --token-env SM_TOKEN
```

It prints `Fake Shopmonkey listening on http://127.0.0.1:PORT` and runs until
you stop it. In another shell, set `SM_URL` to that address and `SM_TOKEN` to
the same value. The adapter is `actdesk.adapters.shopmonkey:Shopmonkey`.

The fake starts with these canned services:

| ID | Service | Price | Bookable |
| --- | --- | --- | --- |
| `cs_1` | Tire rotation | $49.99 | yes |
| `cs_2` | Mount and balance | $120.00 | yes |
| `cs_3` | Internal shop task | $0.00 | no |

Put `cs_1` and `cs_2` in the adapter's `service_minutes`. The fake also has two
customers, `jordan.customer@example.test` and `riley.customer@example.test`,
for the builder checks. A trial assistant makes its own customer at `quote`, so
use `customers: "create"`. The fake forgets everything when it stops.

## 2. Write the desk settings

Save this as `./desk.json` and run `mkdir -p ./state`. Copy the launcher
template, `toolkit/desk/actdesk/templates/START.sh`, to `./START.sh`.

```json
{
  "business_name": "Demo Tire Shop",
  "zone": "America/Chicago",
  "services_wording": {},
  "staff_names": {},
  "rules_text": "Give us 24 hours' notice to change or cancel.",
  "payment_text": "Pay at the visit.",
  "notice_minutes": 1440,
  "identity": {"kind": "guest", "poppy_agents": [{"env": "POPPY_AGENT_ID"}]},
  "customers": "create",
  "smtp": null,
  "approval_routes": ["relayed_yes"],
  "request_id_meta_key": null,
  "state_dir": "./state",
  "listen": {"host": "127.0.0.1", "port_env": "DESK_PORT"},
  "allowed_origins": [],
  "adapter": {
    "module": "actdesk.adapters.shopmonkey:Shopmonkey",
    "settings": {
      "token_env": "SM_TOKEN",
      "base_url": {"env": "SM_URL"},
      "zone": "America/Chicago",
      "bays": 2,
      "hours": {"mon": ["08:00", "17:30"], "tue": ["08:00", "17:30"], "wed": ["08:00", "17:30"],
                "thu": ["08:00", "17:30"], "fri": ["08:00", "17:30"], "sat": ["09:00", "13:00"]},
      "slot_minutes": 30,
      "service_minutes": {"cs_1": 60, "cs_2": 90},
      "lock_file": {"env": "SM_LOCK_FILE"}
    }
  },
  "extensions": null,
  "quote_expiry_minutes": 10,
  "public_url": {"env": "DESK_PUBLIC_URL"}
}
```

Give `lock_file` an absolute path, for example
`export SM_LOCK_FILE="$PWD/state/shopmonkey-write.lock"`. The desk resolves
`state_dir` from the folder that holds `desk.json`, but the adapter resolves a
relative `lock_file` from the folder you start the desk in.

## 3. Start a test assistant

Steps 3 and 4 are a developer outline, not commands you can run end to end:
you write the Python script that plays the assistant and makes the MCP calls.
`scripts/demo.py` in the toolkit repository is one complete example.

The test assistant is `actdesk.testing.poppy_agent`. It has no command line;
use it from the Python script that plays the assistant. It serves its keys on
a random 127.0.0.1 port while your script runs, so keep it running while the
desk is up.

```python
from actdesk.testing.poppy_agent import PoppyAgent

agent = PoppyAgent()
print(agent.client_id)  # the desk needs this in POPPY_AGENT_ID before it starts
origin = "http://127.0.0.1:8100"  # the desk's address, the same as DESK_PUBLIC_URL
headers = {
    "Poppy-Version": "1.0",
    "Poppy-Session": agent.session(origin, "customer-1", htu=origin + "/mcp"),
}
# ... make the MCP calls, then:
agent.close()
```

Make a fresh `Poppy-Session` for every POST to `/mcp`. The second argument
names the customer; keep it the same for one customer's calls. Because the
agent's port is random, start the desk from the same script, after
`PoppyAgent()`, with `POPPY_AGENT_ID` set to `agent.client_id`.

## 4. Start the desk and book

Start the desk with `DESK_PORT`, `DESK_PUBLIC_URL` (`http://127.0.0.1:PORT`),
`POPPY_AGENT_ID`, `SM_TOKEN`, `SM_URL` and `SM_LOCK_FILE` set:

```sh
TOOLKIT="$PWD/toolkit" sh ./START.sh
```

Then, over MCP at `DESK_PUBLIC_URL/mcp`: `offerings`, `availability`, then
`quote` with `name` and a `phone` or `email`. Show the customer the quote's
`ask` word for word. Send `confirm` with `answer: "yes"` only after the
customer agrees, then `status`. Read the booking back from the fake shop:

```sh
curl -sS --noproxy '*' -H "Authorization: Bearer $SM_TOKEN" "$SM_URL/v3/appointment/BOOKING_ID"
```

## 5. Count what happened

`python3 -m actdesk.funnel` counts quotes, approvals and bookings, and
`python3 -m actdesk.links list` lists customer links. With `--settings
./desk.json`, they resolve every environment variable that `desk.json` names,
as the desk does, and fail if one is unset. From a shell without those
variables, use `--state-dir ./state` instead.
