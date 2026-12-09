# Business bridge contract, version 1

Keep the bridge private. The bench listens on `127.0.0.1`. Every request carries
`Authorization: Bearer <bridge secret>`. Load the secret from the environment
and return HTTP 401 when it is missing or wrong. Send JSON bodies with
`Content-Type: application/json`.

| Method and path | JSON request | Success | Other results |
| --- | --- | --- | --- |
| `GET /agent-bridge/version` | | `200 {"bridge_version":1,"calls":["verify-password","account","bookings"]}` | |
| `POST /agent-bridge/verify-password` | `{"identifier":"a@example.test","password":"<submitted password>"}` | `200 {"customer_id":"customer-a","display_name":"Test Customer 1","email":"a@example.test"}` | 401 for an incorrect identifier or password. `identifier` is normalised, as described below |
| `POST /agent-bridge/deliver-code` | `{"email":"a@example.test","code":"<generated code>","expires_in_minutes":5}` | 202 regardless of whether the email exists | `email` is normalised, as described below |
| `POST /agent-bridge/resolve-customer` | `{"email":"a@example.test"}` | `200` with `customer_id`, `display_name`, `email` and boolean `created` | 404 when the customer is missing and new accounts are disabled. `email` is normalised, as described below |
| `GET /agent-bridge/customers/{customer_id}/account` | | `200 {"text":"Your account summary.","data":{"customer_id":"customer-a","email":"a@example.test"}}` | 404 for a missing customer |
| `GET /agent-bridge/customers/{customer_id}/<read>` | | `200` with a non-empty `text` string and a `data` object | 404 for a missing customer |

The front door sends identifiers and emails in one form. The `identifier` in
`verify-password` and the `email` in `deliver-code` and `resolve-customer` are
NFKC-normalised and lower-cased. They never contain whitespace, control or
format characters, because the front door refuses such input before it calls
the bridge. Compare the value with your records without trimming it further.
A business whose sign-in identifiers are case-sensitive cannot use password
sign-in through the front door.

The `calls` array advertises the HTTP call names actually served. Use
`verify-password`, `deliver-code`, `resolve-customer` and `account` for the
fixed calls. For additional reads use the last segment of the operation path.
The example operation `list_my_bookings` uses a path ending in `/bookings`,
so the bridge advertises `bookings`. The front door requires every call
specified in `bridge.json` to be advertised before it begins listening.

Every read is scoped to the customer in its path. The front door will use the
customer ID from the token. The business writes the result text and returns the
structured data. The bridge client reports 5xx, a timeout or a refused
connection as `BridgeUnavailable`.

An operation in `bridge.json` may include a `requirements` array of short
strings for the bridge implementer. If an existing bookings page expires holds
on read, the bridge operation must leave those records alone and describe how
it reports a lapsed hold. The front door validates the array as specification
text. The business implements the requirements in its handler.

## Withdraw a customer's assistant access

Call this route on the front door when a customer changes their password,
closes their account, or has access removed by staff. Authenticate with the
same `Authorization: Bearer <bridge secret>` header used on bridge calls.
The front door revokes the customer's grants and ends their open sign-in page
sessions.

| Method and path on the front door | JSON request | Success | Other results |
| --- | --- | --- | --- |
| `POST /admin/revoke` | `{"customer_id":"customer-a"}` | `200 {"revoked":n}`, where `n` counts revoked grants | 401 for a missing or wrong bearer secret. 400 for invalid JSON or a missing, empty or non-string `customer_id`. |

## Check a bridge

Run the standard-library checker against two synthetic customers.

```sh
python3 bridge-contract-test.py http://127.0.0.1:9000 \
  --secret-env BRIDGE_SECRET --customers-file "$CUSTOMERS_FILE" \
  --spec stub-business/bridge.json
```

Set `BRIDGE_SECRET` in the environment. Put the two customer objects in a JSON
array in a mode-600 file outside the repository. Each object has `username`,
`password`, `id` and an `expected` object with `email`. Other distinctive
expected values can identify a customer's records in additional reads. Use
different IDs and emails for the two customers. The checker prints one line per
fault and exits 1 if any checks fail. It exits 0 on success.
