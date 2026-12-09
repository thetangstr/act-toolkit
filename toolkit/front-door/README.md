# Agents Welcomed front door

This loopback service loads a business bridge spec and verifies the bridge's
version and advertised calls before serving `GET /healthz`. The in-memory
business in `stub-business/` is a worked example of the
[bridge contract](bridge-contract.md).

## Run the checks

Run these commands from `toolkit/front-door/` with Node 24 and Python 3.11 or
newer. The tests generate credentials per run and start their own loopback
listeners on ephemeral ports.

```sh
npm ci --ignore-scripts
node --test test/*.test.ts
npx tsc --noEmit
```

`test/desk-e2e.test.ts` books through the real booking desk, which lives in
another repository. It is skipped unless `ACT_DESK_REPO` names a checkout of
that repository with desk 0.6. It starts the desk in guest mode on the desk's
Shopmonkey fake, signs two customers in through OAuth, and checks the desk's
journal for counts only.

```sh
ACT_DESK_REPO=/path/to/desk-repo node --test test/desk-e2e.test.ts
```

## Start the front door

Set the following environment variables and run `node src/main.ts`.

| Setting | Value |
| --- | --- |
| `PUBLIC_URL` | Pinned HTTPS origin with no path or trailing slash. The resource is this origin followed by `/mcp`. The listener binds to 127.0.0.1 at the origin's port, defaulting to 443. |
| `BRIDGE_SPEC` | Path to the business's bridge JSON, such as `stub-business/bridge.json`. |
| `BRIDGE_URL` | The already running bridge's origin on 127.0.0.1. |
| `BRIDGE_SECRET` | Shared bearer secret. |
| `COOKIE_KEYS` | A comma-separated list of signing keys. |
| `DATA_DIR` | Directory reserved for front-door state. |
| `REGISTRATION` | `both` by default, `dcr_only` or `cimd_only`. |
| `CHATGPT_RESULT_CHALLENGE` | `0` by default or `1`. |
| `TRUST_PROXY` | `0` by default. Set `1` for a trusted local TLS proxy. |
| `TLS_CERT_FILE`, `TLS_KEY_FILE` | Supply both for an HTTPS listener. Leave both unset for a plain HTTP listener. |
| `BENCH_TOKEN` | Optional token that enables bench configuration. |
| `BENCH_ACCESS_TTL`, `BENCH_SESSION_UNTIL` | Optional positive integers for bench mode. Use seconds for the access TTL and Unix epoch seconds for the session end. |
| `DESKS` | Optional path to a desk map. See [Forward to booking desks](#forward-to-booking-desks). |

The stub's `startStubBusiness({ secret })` returns its origin, two generated
customer credentials, the test mailbox and lifecycle helpers. The contract
tests show how to use the stub and checker together.

## Try it on loopback

**Start the stub business.** It has no command line. Save this runner as
`run-stub.ts` in your workspace, next to `./toolkit/`, and run
`BRIDGE_SECRET=... BRIDGE_PORT=8200 node run-stub.ts`. It keeps running and
writes the two test customers' usernames and passwords to a file only you can
read. Set `BRIDGE_URL` to the address it prints and give the front door the
same `BRIDGE_SECRET`.

```ts
import { writeFileSync } from 'node:fs';
import { startStubBusiness } from './toolkit/front-door/stub-business/server.ts';

const stub = await startStubBusiness({ secret: process.env.BRIDGE_SECRET!, port: Number(process.env.BRIDGE_PORT) });
writeFileSync('customers.json', JSON.stringify(stub.customers), { mode: 0o600 });
console.log(`Stub business at ${stub.url}`);
```

**Use HTTPS, even on loopback.** `PUBLIC_URL` must be an HTTPS address. Make
a one-day self-signed certificate for 127.0.0.1, set `TLS_CERT_FILE` and
`TLS_KEY_FILE`, and have your test client trust `fd-cert.pem`:

```sh
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=127.0.0.1 \
  -addext subjectAltName=IP:127.0.0.1 -keyout fd-key.pem -out fd-cert.pem
```

Then `PUBLIC_URL=https://127.0.0.1:8443`.

**Sign in as a scripted assistant.** Keep cookies across these steps, and
send form posts with `Origin: null`, as a browser does on these pages.

1. Register: `POST /reg` with JSON `redirect_uris`, `token_endpoint_auth_method: "none"`,
   `grant_types: ["authorization_code", "refresh_token"]` and `response_types: ["code"]`.
2. `GET /auth` with `response_type=code`, the `client_id`, `redirect_uri`,
   `scope=account`, a `state`, an S256 `code_challenge` and
   `resource=<PUBLIC_URL>/mcp`. Follow the redirect to the `/signin` page.
3. Post the `/signin` form: its hidden `request` and `form_token`, plus
   `username` and `password`.
4. Post the `/approve` form on the next page: its hidden `request` and
   `form_token`, plus `action=approve`. The redirect to your `redirect_uri`
   carries `code`, `state` and `iss`.
5. `POST /token` with `grant_type=authorization_code`, the `code`,
   `code_verifier`, `client_id`, `redirect_uri` and the same `resource`. Use
   the `access_token` as a bearer token on `/mcp`.

The `begin`, `signin` and `approve` helpers in `test/signin.test.ts` do these
steps, and `test/desk-e2e.test.ts` books through a desk with them.

## Forward to booking desks

With `DESKS` set, the front door also lists the desk tools `offerings`,
`availability`, `quote`, `confirm`, `my_bookings`, `status`, `claim_start` and
`claim_finish`, and forwards each call to one business's desk. Every desk tool
takes a required `business` argument naming a business ID from the map. The
front door refuses an unknown business without contacting any desk.

```json
{"fern": {"name": "Fern Studio", "url": "http://127.0.0.1:8100", "secret_env": "FERN_DESK_SECRET"}}
```

Use lowercase business IDs. `url` is the desk's origin with no path: HTTPS, or
HTTP on 127.0.0.1. `secret_env` names the environment variable that holds the
desk's front-door secret: printable ASCII with no spaces. The secret never
leaves the front door. It posts to `<url>/mcp` with a signed assertion that
lives 60 seconds and is good for one call:
`ACT-Door-Assertion: <payload>.<signature>`, both unpadded base64url. The
payload is JSON with `v` (1), `aud` (the business ID), `ref` (the customer's
reference, only when signed in), `iat` and `exp` (Unix seconds,
`exp = iat + 60`) and `jti` (16 random bytes). The signature is
`HMAC-SHA256(secret, "act-door/v1\0" + payload part)`. It sends no
`Authorization` and no `ACT-Customer-Ref`. The desk needs the same secret in
the variable its `identity.front_door_secret_env` names, and the business ID
in `identity.front_door_business`; its `REFERENCE.md` gives the checks.

`ref` is made for that business only:
`base64url(HMAC-SHA256(K, "ref/v1\0" + business ID + "\0" + OAuth subject))`.
`K` is 32 bytes in `DATA_DIR/desk-ref.key`, created with mode 0600 on first
run. Desks never see the OAuth subject, and two desks cannot match customers by
reference. `offerings` and `availability` work signed out and are always sent
without `ref`. The other desk tools need sign-in. The front door
forwards the call's `_meta` except `progressToken`.

The desk never learns the signed-in customer's email or name; it gets only
`ref`. So with `customers: "create"`, a signed-in customer's first `quote`
still needs `name` plus `phone` or `email`, or the desk refuses with
`contact_required`. The desk does not check those details against the
sign-in account.

**Never change `K` or a business ID.** Either change gives every customer a new
reference at that desk, and customers must claim their bookings again. Back up
`desk-ref.key` with the rest of `DATA_DIR`.

Each result is the desk's payload with `business` set to the business's name,
in `structuredContent` and as JSON text. Desk failures, and desk replies over
1 MB, are tool errors that name the business.

## Withdraw a customer's assistant access

Call the front door on password change, account closure, or when staff remove
a customer's access. The call revokes the customer's grants and ends their
open sign-in page sessions. See the [bridge contract](bridge-contract.md#withdraw-a-customers-assistant-access).

| Method and path | Authorization | JSON request | Response |
| --- | --- | --- | --- |
| `POST /admin/revoke` | `Bearer <bridge secret>` | `{"customer_id":"customer-a"}` | `200 {"revoked":n}`, with the number of grants revoked. 401 for a missing or wrong secret. 400 for an invalid body. |
