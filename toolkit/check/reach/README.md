# Wave 0 reachability check

Use Python 3.11 or newer. The checker uses the standard library to speak HTTP and JSON-RPC directly.

```sh
python3 -B reach/reach.py https://127.0.0.1/mcp --ca-file local-ca.pem --out reach-report
python3 -B -m unittest discover -s reach -v
python3 -B -m unittest reach.test_reach
```

For a quick smoke test, run `python3 -B reach/fake_server.py` in another terminal and copy the address it prints.

```sh
python3 -B reach/reach.py http://127.0.0.1:PORT/mcp --only 'D1-2 a,D1-2 d,X-browser'
```

The fake server binds only to loopback and accepts `--fault NAME` to reproduce a fixture failure. Use `--help` for the fault names and TLS options. The suite starts the fixture, generates a throwaway TLS certificate, and supplies both synthetic customers automatically.

## Running a check

- `--mode live` is the default. Use `--only ID,ID` to select checks and `--dialects` to choose versions. Both legacy revisions are required for the full protocol check.
- Use `--profile prd` for the base requirements and `--profile starter` to require the marked starter extras. The report lists exclusions and missing prerequisites.
- Customer checks need a marker-verified bench and a mode-600 JSON file outside a Git repository. Use two distinct entries in `customers`, each with `username`, `id`, and an `expected` object containing distinguishing reply fields. Form sign-in also needs `password`. Top-level `account_tool` and `identity_argument` override `get_my_account` and `account_id`.
- `--signin form` uses the Wave 0 sign-in and approval forms, and takes the route a browser takes. It follows same-origin 301, 302, 303, 307 and 308 redirects, at most five, carrying the cookies set so far. It never follows another 3xx or a redirect to another origin. As a browser does, it reads a backslash before the query as `/`. After a form post, a 307 or 308 re-posts the same body with the same `Origin`, and the other redirects are followed with a GET. It reads forms only from the page it lands on, never from a redirect's body. It posts each form with the `Origin` a browser would send. The page's policy is the last recognised `Referrer-Policy` token over every header line, unless a meta tag holds a valid policy (the legacy `never`, `always`, `default` and `origin-when-crossorigin` included); an empty or unknown meta value is ignored. Under `no-referrer` the `Origin` is `null`, and also under `same-origin` to another origin and under the downgrade policies from https to http; otherwise it is the page's own origin. Evidence records the `Origin` sent. If the landing page has no form the flow fails with the gap `no-form-on-page`, and if a form post is refused it fails with `form-refused`. The approve, switch, cancel and Connections forms work the same way. `--signin code --code-cmd CMD` passes the mailbox address on standard input and reads the code from standard output. `--signin browser` opens the loopback authorization page for manual sign-in and waits for a loopback callback with matching state. Browser-only sign-in cannot supply a page cookie to the checker.
- `--registration auto` tries the available methods. For externally supplied local CIMD, `--client-id-url` needs a loopback document whose `client_id` equals its URL and which declares an available HTTP loopback callback with an explicit port. Use `--client-id` for a registered public client.
- `--withdraw connections`, `revoke-endpoint`, or `cmd:CMD` selects the withdrawal method. A command receives a JSON object with `client_id` and `address` on standard input. Commands run directly as argument vectors.
- `--site-cookie-env NAME` supplies a test website cookie. `--limits signed=60,unsigned=120` overrides quotas declared by the fixture's open operation. `--records-digest-cmd CMD` supplies a synthetic records digest; outside the test suite D1-5 a needs it and otherwise skips with the gap `no-records-digest`.
- `--idle-probe` takes three list measurements after separate 15-minute waits. `--contact` adds operator contact text to the checker user agent.

## What each check measures

| ID | Assertion |
|---|---|
| D1-1 a | TLS validates on port 443 and POST stays on the same host. |
| D1-1 b | Operations lists arrive within ten seconds, including optional idle samples. |
| D1-1 c | Resource metadata names the target address exactly. |
| D1-2 a | Each required protocol revision lists described tools with input schemas and read/write markings. |
| D1-2 b | An unknown method returns its expected error and the next list works. |
| D1-2 c | A broken JSON body receives HTTP 400 or a parse error without a 5xx. |
| D1-2 d | Modern discovery support and advertised revisions are recorded. |
| D1-2 e | Endpoints advertising legacy two-address SSE also work over POST. |
| D1-3 a | An unsigned protected read returns HTTP 401 and a Bearer metadata pointer. |
| D1-3 b | The pointer and well-known resource descriptions agree and put the working issuer first. |
| D1-3 c | Both issuer descriptions identify the issuer and advertise S256. |
| D1-3 d | Public-client registration is advertised or exercised as the run permits. |
| D1-3 e | Measured discovery, registration and token requests each take under ten seconds. |
| D1-3 f | An S256 flow bound to the resource, signed in by the browser route (redirects followed, forms read from the landing page, the browser's `Origin`), obtains access to the expected test record. |
| D1-3 g | Refresh gives new usable access and rejects a made-up refresh token. |
| D1-3 h | Made-up and eligible naturally expired access tokens receive HTTP 401. |
| D1-3 i | The first protected read after withdrawal receives HTTP 401. |
| D1-4 a | The open capabilities operation reports the names in the protocol list. |
| D1-4 b | Signed and unsigned lists contain the same names. |
| D1-4 c | Each synthetic account sees its own record and an extra argument cannot change identity. |
| D1-5 a | Signed-out synthetic operations receive 401 and leave the records digest unchanged. |
| D1-5 b | The test website cookie and page cookie each fail to authorize a protected read. |
| D1-5 c | An unknown Origin receives HTTP 403 and a request without Origin works. |
| D1-5 d | Synthetic quotas enforce their boundary, send Retry-After and preserve the second customer's access. |
| X-meta | Metadata advertises code and refresh and the token endpoint accepts a form exchange. |
| X-refresh | Refresh rotation is recorded for the Claude, ChatGPT and Google callback patterns. |
| X-revoke | Refresh-token revocation ends both access and refresh. |
| X-iss | Success and denial callbacks include the issuer when advertised. |
| X-chatgpt | The ChatGPT user agent receives an in-result challenge and tools declare security schemes. |
| X-hints | The opening instructions mention sign-in and the challenge offers a scope. |
| X-browser | A browser-style GET returns an HTML page. |
| X-conc | Twenty synthetic clients can initialize, list and call concurrently. |
| X-cross | Two synthetic customers complete 100 reads each without crossing records. |
| X-neg | Disposable OAuth flows reject missing or plain PKCE (locally with a 4xx, or by redirecting to the registered callback with `error=invalid_request`, no `code`, and the issuer when advertised), a wrong callback without redirecting, code reuse and a script URI. |
| X-switch | Switching the page account grants B access and preserves A's prior grant. |
| X-secrets | Evidence redacts run credentials and the synthetic error-echo fault is detected. |

## Safety and evidence

The checker accepts the literal host `127.0.0.1` by default. To check another host in live mode, name it with `--allow-host HOST` and include that exact hostname in `REACH_ALLOWED_HOSTS` (comma- or whitespace-separated). Repeat the flag for each authorized host, including any separate document hosts. With `--allow-host HOST --resolve HOST:IP`, the checker dials the specified IP and keeps the named host for TLS verification and the HTTP Host header. Bench mode on a named non-loopback host exits 4 before sending any request. Its HTTP client follows no redirects. OAuth writes require TLS and stay on the validated issuer origin. The published maker callbacks are strings used in registration and comparison. The checker sends no HTTP requests to them.

Live requests start at least one second apart, stop on the first HTTP 429, and cap at 60. Operation calls use declared read-only tools. Registration, sign-in, token exchange and withdrawal require `--mode bench` and a matching marker. Registration also requires `--allow-register`. The marker at `/.well-known/agents-welcomed-bench` returns a JSON `proof` containing the hex HMAC-SHA256 of the exact address under the environment-supplied bench token. For an address ending in `/<company>/mcp`, request the marker at `/.well-known/agents-welcomed-bench/<company>` and use the full connection address in the proof.

Synthetic write, quota, customer-isolation, parallel, account-switch and negative-flow probes (D1-4 c, D1-5 a, D1-5 d, X-conc, X-cross, X-neg, X-switch) run against the bundled in-memory suite and against any `127.0.0.1` server that passes both bench keys: `--mode bench` and a marker whose proof matches the bench token. A live run skips them, and refuses with exit 4 if `--only` names a bench-only one; `--mode bench` without a matching marker is also refused with exit 4. On such a bench any loopback port is accepted, and the D1-1 a row carries `"bench_port": true` and the sentence `Bench port; the port-443 requirement was not tested.` Live mode still requires 443. D1-5 a calls every listed operation not declared open, without a token, and compares the records digest before and after.

The suite advances a test clock for delays, rate windows and token expiry, while exercising real HTTP over loopback TLS. Outside the suite these probes run in real time and are paced for a front door that limits every call: the check waits out one window (61 seconds) before X-conc, X-cross and D1-5 d, and renews both customers' grants after each wait. X-cross still makes 100 reads per customer, A and B in parallel, in batches of at most the signed limit minus five per window. D1-5 d's calls carry `X-Reach-Fixture-Rate: 1` in every bench run; the bundled fake limits only calls with that header, while a real front door ignores it. `X-Reach-Fixture-Timing` is sent only inside the suite. A full external bench run takes about eight minutes. The check serves its own client-identity document only inside the suite; elsewhere a client-identity flow needs `--client-id-url`.

Each sampled list, OAuth discovery, registration and initial token request gets its own ten-second budget. Refresh gets 30 seconds. Other HTTP probes use Claude's documented 240-second tool-call limit as an observation ceiling. The browser callback uses the design's ten-minute sign-in lifetime. See the design's section B4, the checks, and [Platform facts §2.2](../../knowledge/platform-facts.md#22-technical-requirements).

Screen rows and `report.json` give the result and the reason for each skip. A request timeout yields an inconclusive skip because the checker cannot attribute the delay to the host, network or endpoint. The evidence includes the applicable timeout. The `evidence` directory stores structural request/reply transcripts with bodies, credentials and sensitive headers redacted. Each report row is labelled `level: script`. Exit codes are 0 for required checks passing, 1 for a required failure, 2 for unusable arguments or input/output, 3 when the address could not be reached, 4 for safety refusal, and 5 for missing required coverage.

The check measures wire behavior for the tested endpoint and samples. App linking, UI rendering, hosted ingress, public certificates, email delivery, and the behavior of real accounts require separate observations.
