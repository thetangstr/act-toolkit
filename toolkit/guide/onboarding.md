# Onboarding

## What this gets you

A new or returning customer can connect the right account in the assistant's sign-in window and return to the chat.  
The example grants read access. Customer actions that require approval come later.  
Start with a reachable front door, two synthetic customers and either password verification or an accessible test mailbox.

## What to decide

Use the recorded answers in `agent-access/decisions.json`.

| Sections | Office hours | Recommendation |
| --- | --- | --- |
| O1 | OH-05 | Reuse the existing password where its identifier rules match the bridge. Confirm the stored form and case and trimming rules. Use a typed code where appropriate and test delivery. |
| O5 | OH-06 | Direct customers without an account to first-party sign-up. Resume in the assistant once they have an account. |
| O7 | OH-12 | Return the account fields customers recognize, without internal codes, and compare them with the site's account page. |
| O8 | OH-13 | Give text and a link when the customer needs to complete a step on the website. |
| O9 | OH-17 | Maintain a staging copy and two synthetic customers with ordinary sign-in. Give each tester their own mailbox and sessions. |

## Where it goes wrong

The catalogue cases come from one product that has done this. The [catalogue](../knowledge/pitfalls.md) gives a reusable scenario for each ID.

Acceptance scenario [S17](../rules/acceptance.md#s17-another-customer-cannot-read-it)
covers customer isolation. [S19](../rules/acceptance.md#s19-the-assistants-credential-is-refused-at-the-human-step)
sets the credential boundary for a human step. The account connection in
this chapter grants read access. Approval for a business action is a later milestone.

| Section | What happened | What to do | Pitfalls | Where to catch it |
| --- | --- | --- | --- | --- |
| O1 · Typed code | An emailed link opened elsewhere. Email copy differed from the page, and parallel requests cancelled codes. | Enter the code in the original window. Give each request its own expiring code. Match the subject and expiry to the page, show the address used, and offer **Use a different email**. Count guesses only against a code actually issued. | P-033, P-034, P-049 | `--signin code` and code tests |
| O2 · Approve or switch | A switch expired the request, consent silently used the browser account, or another tab attempted to finish the request. | Show **Approve as X**, **Use another account** and **Cancel** on one page. Keep the pending request through a switch. Bind the account only at approval and only from that page session. | P-035, P-036, P-037, P-156 | X-switch and sign-in tests |
| O3 · Separate pages and cookies | Website handlers, social sign-in and other tabs could lose the pending request. A form that passed tests could fail in a real browser. | Use separate sign-in/approval pages and cookies under one host. With `Referrer-Policy: no-referrer`, the browser posts `Origin: null`. Accept it for these own forms with the session and form-token checks, and refuse a foreign origin. Follow redirects and submit the landing page's form with the browser's Origin. Reading a redirect body or omitting Origin leaves this behavior untested. | P-038, P-040, P-045, P-019, P-020 | Page structure and D1-3 f, X-switch |
| O4 · Approve button | The button stayed disabled until a focus signal, with no explanation. | The example enables the button after half a second without a focus rule. Make any longer wait understandable and test focus and tab suspension in the app. | P-039, P-141 | Sign-in unit test and app/device test |
| O5 · Account guidance | The assistant gave the wrong sign-up advice, and sign-ups or other customer types fell through. | State the sign-in rule in opening instructions and report current status in `get_capabilities`. Explain how to finish first-party sign-up and return. Test each supported customer type. | P-041, P-050, P-051 | X-hints, then only in the app for the actual wording |
| O6 · Who is connecting | Supplied app names could impersonate a familiar app, and consent promised the wrong access. | Name a known app using its validated callback. Show the return host and qualifying text for an unknown app. Generate consent text from the live operation list. | P-149, P-150, P-048 | App and sign-in unit tests |
| O7 · Returning records | A returning customer could sign in but saw none of their saved records. | Compare that same customer's returned account and records with the site. Make reads side-effect-free and evaluate time-sensitive state at read time. Report a lapsed hold as lapsed even if reconciliation has yet to write the new state. | P-047 | Compare a synthetic account read with the same account’s website records, then run D1-4 c and X-cross |
| O8 · Links and Connections | Links lost their destination on sign-in or behaved differently in each app's wrapper. Separate sign-in cookies caused surprises. | Return full, first-party addresses from business operations. Preserve the destination through sign-in. `/connections` needs its own sign-in or an existing front-door page session. Website sign-in alone grants no access there. | P-042, P-043, P-044 | Connections test and only in the app for link wrapping |
| O9 · Review and test accounts | Reviewers lacked mailbox access, owner accounts hid setup gaps, parallel testers collided and evidence retained private material. | Offer password and code together on the synthetic bench. Give each tester a separate customer, mailbox and browser profile. Use synthetic records and redact retained evidence. | P-144, P-138, P-139, P-142, P-146 | Test-account setup and evidence review |
| O10 · App and device behavior | The native app could fail to complete sign-in. Device state or assistant memory confused the result. | Tell customers which surface can complete setup, ask them to verify the account shown, and offer a fresh chat for a current account read. Check the original app and device before drawing conclusions. | P-046, P-052, P-140 | Only in the app |

The bridge and front door need one sign-in identifier policy. The front door
rejects whitespace and control or format characters. It keys its attempt
limit on the NFKC-normalised, lower-cased form and sends exactly that form to
the business. The business compares it without trimming again. Use a
different sign-in method if the business requires case-sensitive identifiers.

### Withdraw a customer’s access

On a password change, account closure or staff removal of assistant access,
the business must withdraw the customer's grants and end their open
front-door sign-in page sessions. Send this request from the business backend.
Use the front door’s `PUBLIC_URL` and shared `BRIDGE_SECRET`. For the local
bench, use the certificate from START and replace `customer-a` with the
customer's internal bridge ID.

```sh
curl --silent --show-error --fail-with-body --cacert "$TLS_CERT_FILE" \
  --request POST "$PUBLIC_URL/admin/revoke" \
  --header "Authorization: Bearer $BRIDGE_SECRET" \
  --header 'Content-Type: application/json' \
  --data '{"customer_id":"customer-a"}'
```

HTTP 200 returns `{"revoked":n}` with the number of grants revoked. A missing
or incorrect bearer gets HTTP 401. Invalid JSON or a missing or empty customer
ID gets HTTP 400. Ordinary website sign-out is a separate event. See
[Reachable R11](reachable.md#r11--expiry-and-withdrawal) for expiry and withdrawal.

## The working example

### O1 · Typed code

[`src/code.ts`, lines 17–19](../front-door/src/code.ts#L17-L19)

```ts
  private digest(requestId: string, email: string, code: string): Buffer {
    return createHmac('sha256', this.key).update(JSON.stringify([requestId, email, code])).digest();
  }
```

Copy the code binding to the request and email, and use the address your business gets from its validated identifier policy.

[`src/code.ts`, lines 30–36](../front-door/src/code.ts#L30-L36)

```ts
    // Resending replaces the code without renewing its deadline or restoring guesses.
    const entry = previous && previous.until > now
      ? previous : { digest: null, until: now + codeLifetimeMs, attempts: 0 };
    entry.digest = digest;
    this.requests.set(requestId, entry);
    return code;
  }
```

Copy the resend logic and make your delivery message use the configured expiry, ten minutes in the example.

Implement [`deliver-code` and `resolve-customer`](../front-door/bridge-contract.md)
and use the subject `Your <business name> sign-in code: <six digits>`.

### O2 · Approve or switch

[`src/pages.ts`, lines 560–565](../front-door/src/pages.ts#L560-L565)

```ts
      switch (form.get('action')) {
        case 'switch':
          session.customer = undefined;
          session.version = opaque();
          item.code = undefined;
          sendForm(response, item, session);
```

Copy the switch handler and clear your selected account without replacing the pending authorization request.

[`src/pages.ts`, lines 570–575](../front-door/src/pages.ts#L570-L575)

```ts
        case 'approve':
          if (session.customer) {
            await finish(request, response, item, session.customer);
            return;
          }
          break;
```

Copy the approve-only handoff, and use the customer ID from your verified page session when [creating the grant](../front-door/src/pages.ts#L398-L403).

### O3 · Separate pages and cookies

[`src/pages.ts`, lines 64–69](../front-door/src/pages.ts#L64-L69)

```ts
function savePageCookie(response: ServerResponse, session: Session): void {
  const cookies = response.getHeader('Set-Cookie');
  const existing = cookies === undefined ? [] : Array.isArray(cookies) ? cookies : [String(cookies)];
  response.setHeader('Set-Cookie', [...existing,
    `${pageCookie}=${session.id}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=${pageLifetime}`]);
}
```

Copy the host-only, secure page cookie and choose a name reserved for your front-door session, separate from website sign-in.

### O4 · Approve button

[`src/pages.ts`, lines 191–195](../front-door/src/pages.ts#L191-L195)

```ts
        + `<form method="post" action="/approve">${approveFields}`
        + `<button id="approve" name="action" value="approve" disabled>Approve as ${account}</button> `
        + '<button name="action" value="switch">Use another account</button> '
        + '<button name="action" value="deny">Cancel</button></form>'
        + `<script nonce="${nonce}">setTimeout(() => { document.getElementById('approve').disabled = false }, 500)</script>`),
```

Copy the nonce and timed button enablement, and use the sign-in label for your verified account.

### O5 · Account guidance

[`src/mcp.ts`, lines 108–114](../front-door/src/mcp.ts#L108-L114)

```ts
  const instructions = [
    'This connection uses sign-in.',
    spec.open_operation ? 'get_capabilities is open.' : 'get_capabilities requires sign-in.',
    'If the connection is connected, it is already signed in.',
    spec.signin.new_accounts ? 'Signing in can create an account.' : 'Signing in requires an existing account.',
  ].join(' ');
  const signedInLine = 'This connection is signed in; get_my_account shows which account.';
```

Copy the opening and signed-in instructions and set `signin.new_accounts` and `open_operation` to match your business.

### O6 · Who is connecting

[`src/pages.ts`, lines 166–171](../front-door/src/pages.ts#L166-L171)

```ts
  function show(item: Pending, session: Session, message?: string) {
    const { app, host } = describeRedirect(item.redirect);
    const name = sanitizeClientName(item.clientName);
    const label = app ?? (name ? 'an app calling itself ' + name : 'an app');
    const notice = formNotice(message);
    const heading = `<h1>Return to ${html(host)}</h1><p>Connect ${html(spec.business.name)} to ${html(label)}.</p>`;
```

Copy the validated callback label and show your business name from the bridge spec.

[`src/pages.ts`, lines 182–184](../front-door/src/pages.ts#L182-L184)

```ts
    const account = html(session.customer.email || session.customer.display_name);
    const operations = tools.map(({ name, title }) =>
      `<li>${html(title)} (<code>${html(name)}</code>) · Read only</li>`).join('');
```

Copy the escaped operation list and populate it with titles and tool names from your own spec.

### O7 · Returning records

[`src/bridge.ts`, lines 70–77](../front-door/src/bridge.ts#L70-L77)

```ts
  read(path: string, customerId: string): Promise<ReadResult | null> {
    const match = customerReadPath.exec(path);
    if (!match || !customerId || customerId === '.' || customerId === '..') {
      return Promise.reject(new Error('Invalid bridge read path or customer id'));
    }
    return this.request<ReadResult | null>(
      `customers/${encodeURIComponent(customerId)}/${match[1]}`, undefined, 404, isReadResult);
  }
```

Copy the customer-scoped read and implement your account handler using the same customer record as your website account page.

### O8 · Links and Connections

[`src/mcp.ts`, lines 145–151](../front-door/src/mcp.ts#L145-L151)

```ts
      if (typeof customer !== 'string') return toolError(signIn.description);
      try {
        const read = await bridge.read(tool.path, customer);
        if (!read) return toolError('The requested information is unavailable.');
        return tool.name === account
          ? textResult(`${read.text}\nManage your connections: ${connections}`, { ...read.data, connections })
          : textResult(read.text, read.data);
```

Copy the first-party Connections link in the account result and set its origin to your front door’s public address.

A direct visit to `/connections` can start password sign-in on that page.
With code-only configuration, first connect through the assistant sign-in
flow to obtain a page session before opening `/connections` in that browser.

### O9 · Review and test accounts

[`src/pages.ts`, lines 92–96](../front-door/src/pages.ts#L92-L96)

```ts
export function createPages({ config, spec, bridge, provider, store }:
  { config: Config; spec: BridgeSpec; bridge: BridgeClient; provider: Provider; store: FileStore }) {
  const tools = operationsFor(spec);
  const passwordEnabled = spec.signin.methods.includes('password');
  const codeEnabled = spec.signin.methods.includes('email_code');
```

Copy the independently enabled sign-in methods, and use the ones your test bridge can serve with separate synthetic customers and mailboxes.

The [bundled bridge spec](../front-door/stub-business/bridge.json) enables
both methods. From a business root holding the export, install the locked
dependencies as in [START.md](../START.md#2-the-front-door) and run the code,
page and typed-code reach tests. The fixtures start their own loopback services
and use a synthetic mailbox.

```sh
(cd agents-welcomed/front-door && node --test test/code.test.ts test/signin.test.ts test/reach-code.test.ts)
```

You may do this differently. The check decides, not the example

## The check to run

For a password-form sign-in, use the [Reachable command](reachable.md#the-check-to-run).
For a typed code, set the same values from [START.md](../START.md#3-check-your-work).
Set `AW_MAILBOX` to the absolute path of the bench mailbox JSONL file written
by the stub's `mailboxFile` option. Keep it outside the repository with mode
600. For a business mailbox, provide a local helper that reads one synthetic
customer's address from standard input and prints only their newest code.
The two customer objects still need `username`, `id` and distinguishing
`expected` fields. Password fields are optional for the typed-code run.

```sh
AW_CODE_CMD="python3 agents-welcomed/front-door/stub-business/read-code.py '$AW_MAILBOX'"
python3 agents-welcomed/check/reach/reach.py "$AW_ADDRESS" --ca-file "$AW_CA" --mode bench --bench-token-env AW_BENCH \
  --allow-register --customers-file "$AW_CUSTOMERS" --withdraw connections --records-digest-cmd "$AW_DIGEST_CMD" --profile starter \
  --signin code --code-cmd "$AW_CODE_CMD" --site-cookie-env AW_SITE_COOKIE
```

Exit 0 means required rows passed for this synthetic flow. Start with these
rows in `reach-report/report.json` when debugging onboarding.

| Row or exit | Where to look |
| --- | --- |
| D1-3 f | Follow the redirect to the landing page. For `no-form-on-page`, inspect the final page and cookies. For `form-refused`, check the browser-equivalent Origin, sign-in response and form token. With codes, check the specific request, delivery and helper output. |
| D1-4 c or X-cross | Compare both fixtures' identity and expected fields with the business's account records. Check that an input field cannot choose whose records are read. |
| X-switch | Check that switching keeps the pending request and that customer A's prior grant still works. |
| D1-3 i or D1-5 b | Verify the Connections session and withdrawal, and check both cookie-only denials. |
| Exit 1 or 5 | Inspect the required failed or skipped row. See the [check reference](../check/reach/README.md#what-each-check-measures) and check `BENCH_ACCESS_TTL=90` and the synthetic site-cookie input. |
| Exit 2, 3 or 4 | Check configuration and helper commands, loopback TLS reachability or the bench marker respectively. |

A pass covers the script's synthetic sign-in, account selection and callback.
Actual inbox delivery, the assistant's own sign-in window and return to chat,
link wrappers and phone behavior each need a real app session.

## Evidence

A `bench` cell credits the named script run. The command runs from
`agents-welcomed/front-door/`. `not_tried` means no run supports that cell.

| Section | Claude | ChatGPT | Gemini | Muse |
| --- | --- | --- | --- | --- |
| O1 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| O2 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| O3 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| O4 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| O5 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| O6 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | not_tried |
| O7 | not_tried | not_tried | not_tried | not_tried |
| O8 | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) | bench (2026-11-23, node --test test/*.test.ts) |
| O9 | not_tried | not_tried | not_tried | not_tried |
| O10 | not_tried | not_tried | not_tried | not_tried |

## Not covered

- Consumer app and phone sign-in observations, mailbox deliverability and unattended sign-in.
- Approval for business actions, result cards, payment, paywall and workflows.
- Directory-specific reviewer access and listing.
