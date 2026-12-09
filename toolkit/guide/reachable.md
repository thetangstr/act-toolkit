# Reachable

## What this gets you

Give a client one HTTPS address that lists read-only operations, points to sign-in and refuses calls that lack access.  
Customer sign-in and return to the chat are the next chapter.  
Bring the office-hours map, a validated bridge spec and two synthetic customer accounts, or start with the bundled bench.

## What to decide

Read the recorded choices in `agent-access/decisions.json`. The office-hours recommendations below are the starting point for those choices.

| Sections | Office hours | Recommendation |
| --- | --- | --- |
| R1 | OH-01, OH-04 | Change the application or use an existing customer-scoped interface. Put the front door in front of your current sign-in and add the private bridge calls. |
| R2 | OH-03, OH-16, OH-21 | Reserve a stable, business-controlled address and name. Set the address and sign-in arrangement before the first customer connects. Make both the connection and sign-in routes reachable from the approved test surface. |
| R7, R10 | OH-02 | Start with private connections in Claude, ChatGPT, Gemini and Muse. Check each separately. |
| R8 | OH-07, OH-08 | Publish a read-only description of what you offer. Show account records only to their signed-in owner. |
| R9 | OH-15 | Start at 60 signed-in and 120 unsigned requests per minute and measure demand. |
| R11 | OH-14 | Provide Connected assistants and revoke access on password changes, account closure and staff withdrawal. Keep ordinary site sign-out separate. |
| R12 | OH-18 | Name the owner who handles alerts and reruns the check. |

## Where it goes wrong

The catalogue cases come from one product that has done this. The [catalogue](../knowledge/pitfalls.md) gives a reusable scenario for each ID.

The kit's rules cover [identity from sign-in](../rules/rules.md#r4-identity-comes-from-sign-in),
[private recovery](../rules/rules.md#r8-recoverable-and-private) and
[honest evidence](../rules/rules.md#r9-honest-labels). Use acceptance scenarios
[S7](../rules/acceptance.md#s7-identity-in-arguments-is-ignored) for argument
isolation, [S17](../rules/acceptance.md#s17-another-customer-cannot-read-it)
for record isolation, and [S21](../rules/acceptance.md#s21-a-customer-can-withdraw-an-assistants-access)
for withdrawing access.

| Section | What happened | What to do | Pitfalls | Where to catch it |
| --- | --- | --- | --- | --- |
| R1 · One front door | An authorization server lacked required features, and the assistant service called business endpoints that did not exist. Either layer could be deployed first. | Put MCP and OAuth at the front door. Keep customer identity, current records and private bridge handlers in the business. Verify the bridge contract and compatibility in both deployment orders. | P-001, P-013, P-145 | Bridge contract test |
| R2 · Address and name | The provisional hostname became the connection identity, a fresh build failed, and a safety guard or stale path sent clients to the wrong endpoint. | Pin an HTTPS origin under the business's control, derive the resource as its exact `/mcp` URL and install from the lockfile. Test the environment guards and compare discovery with the published address. | P-010, P-014, P-016, P-137 | D1-1 a, b, c |
| R3 · Both protocol generations | A shared server hung or failed on initial requests, and request identity could carry over between customers. | Support legacy initialization and modern discovery on one handler. Create a fresh MCP server per request and keep identity request-local. | P-012, P-151 | D1-2 a to e, X-conc, X-cross |
| R4 · Browser setup page | Opening the MCP address showed a protocol error, and menu steps went stale. | Serve setup HTML at the same address for a browser. Date the menu instructions and give someone ownership of changes. | P-015, P-023 | X-browser and app walkthrough |
| R5 · Sign-in refusal | Lazy sign-in made a protected tool look anonymous. One app needed a different challenge. | Return a Bearer metadata pointer with HTTP 401 for protected unsigned calls. For the ChatGPT result-challenge option, advertise security schemes and return the challenge in the tool result. Exercise both shapes. | P-017, P-018 | D1-3 a, X-chatgpt, X-hints |
| R6 · Discovery before sign-in | Clients found mismatched metadata and authorization that lacked required features. | Serve protected-resource and issuer descriptions before sign-in. Publish the exact resource, put the working issuer first, and advertise code, refresh and S256. | P-001, P-016 | D1-3 b, c, e, X-meta |
| R7 · Client identity | Reconnects registered new IDs. Makers differed on registration and refresh. Anyone could supply a familiar client name. | Support dynamic client registration (DCR) and Client ID Metadata Documents (CIMD) where appropriate. Validate the exact callback, use a recognized return address for maker-specific display and refresh behavior, and derive customer authority from the grant. A client ID identifies its own registration and grant, never the maker or customer. | P-021, P-031, P-149, P-150 | D1-3 d, X-neg |
| R8 · Operations and effects | Clients cached competing versions of the list, and a read label hid writes. | Return the same list signed in and out. Keep `get_capabilities` aligned with it when enabled. Make each read side-effect-free and current. A lapsed hold must never appear as held. | P-011, P-025, P-083 | D1-4 a, b, records and state checks in the business |
| R9 · Boundaries | Website credentials were mistaken for assistant credentials, logs carried private values and a lookup published data. | Bind opaque tokens to this resource, refuse unrelated origins and cookies, limit requests, and log fixed fields. Use synthetic examples, audit storage effects and check evidence redaction. | P-148, P-152, P-153, P-158, P-159 | D1-5 a to d, X-secrets |
| R10 · Connection menus and phones | Custom connection menus, plans and mobile behavior differed. A similarly named connection could be selected by mistake. | Use the dated steps, test the actual customer's eligibility and device, and confirm the selected connection with a distinctive account read and a server receipt. | P-022, P-024, P-026, P-030 | Only in the app (D1-6) |
| R11 · Expiry and withdrawal | Tokens expired unexpectedly, website sign-out sometimes revoked too much and app-side disconnect sometimes revoked nothing. | Check refresh and natural expiry. Exercise the Connected assistants page, OAuth revocation and business withdrawal. A password change, account closure or staff withdrawal must also end the customer's open sign-in page sessions. | P-027, P-028, P-157 | D1-3 g, h, i, X-revoke, X-refresh and page-session tests |
| R12 · Caller and unattended access | Logs could not distinguish callers. An unattended job could not use a browser flow. | Record the bounded user-agent family and the validated return host for diagnosis. Plan unattended credentials separately if needed. | P-029, P-032 | Tests for allowed log fields and credential redaction |
| R13 · Evidence | Unit checks passed while staging sign-in failed. A smoke check created paid work. | Check staging sign-in before customer work and use synthetic reads for repeatable probes. Keep the report's `"level": "script"` label. | P-135, P-136, P-143 | Check report and app sessions |

Behind a shared ingress address, address-based limits collapse all callers
seen under that address into one bucket. Client identity documents also need a
separate test-mode policy because the current bench serves or accepts local
documents under loopback rules. Hosted ingress and hosted CIMD in test mode
are not yet handled.

Start the door with `CHATGPT_RESULT_CHALLENGE=1` to exercise the tool-result
refusal in X-chatgpt as well as the HTTP 401 refusal in D1-3 a. With the
flag off, X-chatgpt gets the generic HTTP 401 and records the optional row
as `record` with an `incomplete` message. The second refusal has no passing
evidence in that run, even if the required rows give exit 0.

## The working example

Use [START.md](../START.md) to install the locked dependencies and connect
the [front door](../front-door/README.md) to your synthetic business.

### R1 · One front door

[`src/server.ts`, lines 23–28](../front-door/src/server.ts#L23-L28)

```ts
  const spec = loadBridgeSpec(config.bridgeSpecPath);
  const bridge = new BridgeClient(config.bridgeUrl, config.bridgeSecret);
  const version = await bridge.version();
  if (version.bridge_version !== spec.bridge_version) {
    throw new Error(`Bridge version must be ${spec.bridge_version}`);
  }
```

Copy the version check and point the client at your own private bridge and spec.

### R2 · Address and name

[`src/config.ts`, lines 115–122](../front-door/src/config.ts#L115-L122)

```ts
  return {
    publicUrl,
    resource: `${publicUrl}/mcp`,
    bridgeSpecPath: required('BRIDGE_SPEC'),
    bridgeUrl,
    bridgeSecret: required('BRIDGE_SECRET'),
    cookieKeys,
    dataDir: required('DATA_DIR'),
```

Copy the origin-to-resource mapping and set `PUBLIC_URL`, `BRIDGE_SPEC` and the bridge settings for your business.

### R3 · Both protocol generations

[`src/mcp.ts`, lines 118–122](../front-door/src/mcp.ts#L118-L122)

```ts
  const handler = createMcpHandler(({ authInfo }) => {
    const server = new McpServer({ name: spec.business.name, version: '1.0.0' }, {
      instructions, capabilities: { tools: { listChanged: false } },
    });
    const customer = authInfo?.extra?.customerId;
```

Copy the request-local server factory with [stateless legacy support](../front-door/src/mcp.ts#L155-L157) and supply your own business name and opening instructions.

### R4 · Browser setup page

[`src/metadata.ts`, lines 31–36](../front-door/src/metadata.ts#L31-L36)

```ts
  const sections = Object.entries(steps as Record<string, Setup>).map(([app, entry]) =>
    `<section>
      <h2>${escapeHtml(app)}</h2>
      <p>Documentation checked <time datetime="${escapeHtml(entry.last_checked)}">${escapeHtml(entry.last_checked)}</time>.</p>
      <ol>${entry.steps.map((step) => `<li>${escapeHtml(step)}</li>`).join('')}</ol>
    </section>`).join('\n');
```

Copy the escaped, dated steps and update [the setup instructions](../knowledge/setup-steps.json) for your connection.

### R5 · Sign-in refusal

[`src/mcp.ts`, lines 213–216](../front-door/src/mcp.ts#L213-L216)

```ts
      if (!grant && callsProtectedTool(body, spec) && !(config.chatgptResultChallenge && isChatGptClient(userAgent))) {
        outcome = 'sign_in_required';
        return rpcError(401, -32000, signIn.description, body, { 'www-authenticate': signInChallenge });
      }
```

Copy the HTTP 401 gate and point the Bearer challenge at your resource metadata.

[`src/mcp.ts`, lines 128–133](../front-door/src/mcp.ts#L128-L133)

```ts
      if (typeof customer !== 'string' && needsSignIn(tool.name)) {
        return {
          ...toolError(signIn.description),
          _meta: { 'mcp/www_authenticate': [signInChallenge] },
        };
      }
```

Copy the in-result challenge and use the same metadata pointer and sign-in scope as your HTTP 401.

[`src/mcp.ts`, lines 94–102](../front-door/src/mcp.ts#L94-L102)

```ts
  const catalogue = tools.map(({ name, title, description }) => {
    const securitySchemes = needsSignIn(name) ? [{ type: 'oauth2', scopes: ['account'] }] : [{ type: 'noauth' }];
    return {
      name, title, description, securitySchemes,
      _meta: { securitySchemes },
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
      inputSchema: { type: 'object' as const, properties: {} },
    };
  });
```

Copy the security scheme declarations and mark each of your own tools according to whether it needs sign-in.

### R6 · Discovery before sign-in

[`src/metadata.ts`, lines 4–12](../front-door/src/metadata.ts#L4-L12)

```ts
export function protectedResourceMetadata(config: Config, spec: BridgeSpec): object {
  return {
    resource: config.resource,
    authorization_servers: [config.publicUrl],
    resource_name: spec.business.name,
    scopes_supported: ['account'],
    bearer_methods_supported: ['header'],
  };
}
```

Copy the protected-resource description and supply your HTTPS origin, exact resource and business name in the configuration and spec.

### R7 · Client identity

[`src/authz.ts`, lines 149–158](../front-door/src/authz.ts#L149-L158)

```ts
      registration: { enabled: dcr, issueRegistrationAccessToken: dcr },
      registrationManagement: { enabled: dcr },
      revocation: { enabled: true, allowedPolicy: (_ctx: Context, client: Client, token: { clientId: string }) =>
        client.clientId === token.clientId },
      clientIdMetadataDocument: {
        enabled: config.registration !== 'dcr_only',
        ack: 'draft-03',
        allowFetch: (_ctx: Context, id: string) => config.bench ? isLoopbackDocument(id) : !isLoopbackDocument(id),
        cacheDuration: { min: 3600, max: 3600 },
      },
```

Copy the registration options and select the methods your test environment supports.

[`src/apps.ts`, lines 16–22](../front-door/src/apps.ts#L16-L22)

```ts
export function describeRedirect(uri: string): { app: App | null; host: string } {
  const host = URL.parse(uri)?.hostname ?? '';
  for (const app of Object.keys(knownApps.apps) as App[]) {
    if (knownApps.apps[app].some((prefix) => strictHttpsMatch(uri, prefix))) return { app, host };
  }
  return { app: null, host };
}
```

Copy the callback-based app label and update the registered patterns when you verify new return addresses.

### R8 · Operations and effects

[`src/mcp.ts`, lines 79–85](../front-door/src/mcp.ts#L79-L85)

```ts
export function operationsFor(spec: BridgeSpec) {
  return [
    { name: capabilities, title: 'Connection capabilities', description: 'See what this connection can do and which tools need sign-in.', path: null },
    { name: account, title: 'My account', description: 'Show the signed-in customer’s account and where to manage connections.', path: accountPath },
    ...spec.operations,
  ];
}
```

Copy the single operation list used by `tools/list` and `get_capabilities`, and fill `spec.operations` with your own customer-scoped reads.

### R9 · Boundaries

[`src/authz.ts`, lines 162–169](../front-door/src/authz.ts#L162-L169)

```ts
        defaultResource: (_ctx: Context, _client: Client, candidates?: string[]) => {
          if (candidates?.length === 1 && candidates[0] === config.resource) return config.resource;
          throw new errors.InvalidTarget('resource indicator required');
        },
        getResourceServerInfo: (_ctx: Context, indicator: string) => {
          if (indicator !== config.resource) throw new errors.InvalidTarget();
          return { scope: 'account', audience: config.resource, accessTokenFormat: 'opaque' };
        },
```

Copy the exact audience policy for opaque tokens and set the resource to your publicly registered MCP address.

[`src/mcp.ts`, lines 202–211](../front-door/src/mcp.ts#L202-L211)

```ts
      const key = grant ? `customer:${grant.customerId}` : `peer:${peer.ip}`;
      const limit = grant ? spec.limits.signed : spec.limits.unsigned;
      const count = Array.isArray(body) ? body.length || 1 : 1;
      const now = performance.now();
      for (let index = 0; index < count; index++) {
        const quota = limiter.check(key, limit, now);
        if (!quota.ok) {
          outcome = 'rate_limited';
          return rpcError(429, -32000, 'Too many requests.', body, { 'retry-after': String(quota.retryAfter) });
        }
```

Copy the customer and peer quota keys and set the signed and unsigned limits in your business spec.

[`src/log.ts`, lines 27–36](../front-door/src/log.ts#L27-L36)

```ts
export function logRequest(values: LogFields): void {
  for (const key of Reflect.ownKeys(values)) {
    if (!Object.hasOwn(fields, key)) throw new Error('Unexpected request log field');
  }
  const entry = Object.fromEntries(Object.entries(fields).map(([key, kind]) => {
    const value = values[key as keyof LogFields];
    const valid = Object.hasOwn(values, key) && (kind === 'nullable'
      ? value === null || typeof value === 'string'
      : typeof value === kind);
    if (!valid) throw new Error(`Invalid request log field: ${key}`);
```

Copy the log field validation and keep any fields you add on an explicit allowlist after checking them for private values.

### R10 · Connection menus and phones

These are the published setup conditions in the 2026-11-22
[platform snapshot](../knowledge/platform-facts.md#5-comparison-table). Use
[the dated menu steps](../knowledge/setup-steps.json) in an approved app session.

| Assistant | Where to add and what to check |
| --- | --- |
| ChatGPT | Add on web through Plugins. Published full MCP access is for Business and Enterprise/Edu, with workspace permissions. The help page describes read/fetch for Pro. Free, Go, Plus and using a web-added plugin on mobile need verification. Older instructions may mention Developer Mode. |
| Claude | Use Add custom connector on web. Free allows one. Paid individual plans are listed, and on Team or Enterprise an Owner adds it. The docs describe use on mobile after connection. Adding on mobile needs verification. |
| Gemini | Add on web through Connected Apps using an eligible US adult personal account with History on and English. The docs describe use on web and mobile after connection. Use `@` to select the app. |
| Muse | Ask Muse in chat for a Custom Connector. Availability is limited. The custom OAuth connection route, and any difference by device, need an in-app test. |

### R11 · Expiry and withdrawal

[`src/pages.ts`, lines 500–505](../front-door/src/pages.ts#L500-L505)

```ts
      const revoked = await store.revokeCustomer(customerId);
      for (const [id, session] of sessions) {
        if (session.customer?.customer_id === customerId) sessions.delete(id);
      }
      response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
        .end(JSON.stringify({ revoked }));
```

Copy grant and page-session withdrawal together and call it from your business’s password-change, account-closure and staff access-removal handlers.

See [Onboarding](onboarding.md#withdraw-a-customers-access) for the request
and [the check reference](../check/reach/README.md#what-each-check-measures)
for OAuth token revocation, Connected assistants, refresh and expiry.

### R12 · Caller and unattended access

[`src/mcp.ts`, lines 237–243](../front-door/src/mcp.ts#L237-L243)

```ts
        revision: typeof revision === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(revision) ? revision : null,
        origin_present: origin !== undefined,
        ua_family: userAgentFamily(userAgent),
        client_id: grant?.clientId ?? null,
        redirect_host: grant?.redirectHost ?? null,
        customer_hash: grant ? createHmac('sha256', config.cookieKeys[0]).update(grant.customerId).digest('hex') : null,
      });
```

Copy the bounded user-agent family and registered return host, and connect these fields to your own operational alerts.

You may do this differently. The check decides, not the example

## The check to run

From the business root, prepare the environment described in
[START.md](../START.md#3-check-your-work), including `AW_SITE_COOKIE`.
Run this full password-form variant against the synthetic HTTPS bench.

```sh
python3 agents-welcomed/check/reach/reach.py "$AW_ADDRESS" --ca-file "$AW_CA" --mode bench --bench-token-env AW_BENCH \
  --allow-register --customers-file "$AW_CUSTOMERS" --withdraw connections --records-digest-cmd "$AW_DIGEST_CMD" --profile starter \
  --site-cookie-env AW_SITE_COOKIE
```

Pass means exit 0 for the required rows in `reach-report/report.json`.
This loopback run uses the bench's port. Run the transport and timing checks
again at the actual deployment boundary when authorized. The
[check reference](../check/reach/README.md#what-each-check-measures) explains every row.

| Exit | Where to look |
| --- | --- |
| 1 | A required row failed. For D1-1, inspect certificate, exact address and response time. For D1-2, inspect protocol negotiation, invalid messages and recovery. For D1-3, inspect the indicated discovery, challenge, registration, sign-in, refresh, expiry or withdrawal path. For D1-4, check the operation list and customer scope. For D1-5, verify effects, cookie isolation, refused origins and quotas. Look up X rows by ID in the check reference. |
| 2 | Check flags, customer file shape and mode, and local helper commands. |
| 3 | Check the listener, loopback address and CA file. |
| 4 | Check the loopback target and the bench token/marker match. |
| 5 | Read the required skipped rows and supply the missing inputs. D1-3 h needs `BENCH_ACCESS_TTL=90`. D1-5 b needs the synthetic site cookie as well as a successful page flow. |

For a second check on protocol behavior, use MCP Inspector 2.10.1 and MCP
Conformance 0.2.0-alpha.12 on the synthetic listener. With the two CLI
executables on your path, inspect the modern tools list and validate it.

```sh
export MCP_INSPECTOR_SECRET_STORE=memory MCP_INSPECTOR_PERSIST_TOKENS=none
NODE_EXTRA_CA_CERTS="$AW_CA" mcp-inspector --cli "$AW_ADDRESS" --transport http --protocol-era modern \
  --method tools/list --format json --stored-auth-only
NODE_EXTRA_CA_CERTS="$AW_CA" conformance server --url "$AW_ADDRESS" --spec-version 2026-07-28 --scenario tools-list
```

The loopback comparison also exercised discovery and parts of the
handshake, OAuth metadata and code exchange. Use the reachability check
above for the business-level assertions in the right column.

| Check family | Inspector and conformance coverage | Use the reachability check for |
| --- | --- | --- |
| D1-1 serving | None | TLS port, exact resource, list and idle timing |
| D1-2 protocol | Discovery covered, handshake/list and modern unknown method partial | Read/write markings, legacy recovery, broken JSON and SSE-only classification |
| D1-3 authorization | Generic 401, metadata and S256 exchange partial | Both challenge shapes, matching metadata, timing, actual account read, refresh, expiry and immediate post-withdrawal refusal |
| D1-4 and D1-5 business and safety | Partial mismatched Host/Origin probe, otherwise no product coverage | List equality, isolation, records digest, cookie denial, a foreign origin with normal Host, and quotas |
| X starter extras | Token-form exchange and issuer handling partial | Exact starter assertions, HTML setup page, pacing, concurrency, negative flows, account switch and redaction |

Inspector gives structured list/call results and recognizes a generic 401.
Conformance's server and authorization scenarios target different endpoints.
Its client scenarios drive controlled fixtures. Verbose authorization output
can include a live code in a callback URL. Keep that output out of retained
evidence and use only synthetic credentials.

A bench pass establishes the named wire behavior for the run. App installation,
in-app prompts, eligibility, mobile setup, public TLS and hosted limits each
need their own verification.

## Evidence

A `bench` cell credits a script run for the shared behavior or for a
simulated maker pattern. The command runs from `agents-welcomed/front-door/`.
`not_tried` means no run supports that cell.

| Section | Claude | ChatGPT | Gemini | Muse |
| --- | --- | --- | --- | --- |
| R1 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R2 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R3 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R4 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R5 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | not_tried |
| R6 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R7 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | not_tried |
| R8 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R9 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R10 | not_tried | not_tried | not_tried | not_tried |
| R11 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R12 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| R13 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |

## Not covered

- P-029 · Credentials and lifecycle for unattended clients.
- Hosted ingress, live client identity documents and public certificate verification.
- Directory submission, listing, in-chat results, customer approval, payments and workflow completion.
