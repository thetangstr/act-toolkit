import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { request as httpsRequest } from 'node:https';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { BridgeClient } from '../src/bridge.ts';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { FileStore } from '../src/store.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';

type Customer = Awaited<ReturnType<typeof startStubBusiness>>['customers'][number];
type Fields = Record<string, string>;
export const opaque = () => randomBytes(32).toString('base64url');
const callback = 'http://127.0.0.1:41001/callback';
const google = 'https://oauth-redirect.googleusercontent.com/r/bench-user';

export async function loopbackPort() {
  const server = createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const address = server.address();
  assert(address && typeof address !== 'string');
  await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
  return address.port;
}

export function tlsDirectory(t: TestContext) {
  const dir = mkdtempSync(join(tmpdir(), 'aw-oauth-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const cert = join(dir, 'cert.pem');
  const key = join(dir, 'key.pem');
  execFileSync('openssl', [
    'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
    '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', key, '-out', cert,
  ], { stdio: 'ignore' });
  return { dir, cert, key, ca: readFileSync(cert) };
}

export class Browser {
  private readonly cookies = new Map<string, { name: string; pair: string; path: string }>();
  private readonly origin: string;
  private readonly ca: Buffer;

  constructor(origin: string, ca: Buffer) {
    this.origin = origin;
    this.ca = ca;
  }

  pageCookie() {
    return [...this.cookies.values()].find(({ name }) => name === '__Host-aw_page')?.pair ?? '';
  }

  clear() { this.cookies.clear(); }

  request(target: string, method = 'GET', fields?: Fields, extra: Fields = {}, rawBody?: string) {
    const url = new URL(target, this.origin);
    assert.equal(url.origin, this.origin, 'test requests remain on the front door');
    const cookie = [...this.cookies.values()]
      .filter(({ path }) => path === '/' || url.pathname === path || url.pathname.startsWith(path + '/'))
      .map(({ pair }) => pair).join('; ');
    const body = rawBody ?? (fields ? new URLSearchParams(fields).toString() : undefined);
    return new Promise<{
      status: number; headers: import('node:http').IncomingHttpHeaders; html: string; json: () => any;
    }>((resolve, reject) => {
      const request = httpsRequest(url, {
        method, ca: this.ca, agent: false,
        headers: {
          ...(cookie ? { cookie } : {}),
          ...(body === undefined ? {} : {
            'content-type': 'application/x-www-form-urlencoded', 'content-length': String(Buffer.byteLength(body)),
          }),
          ...extra,
        },
      }, (response) => {
        for (const entry of response.headers['set-cookie'] ?? []) {
          const [pair, ...attrs] = entry.split(/;\s*/);
          const name = pair.split('=')[0];
          const path = attrs.find((attr) => /^path=/i.test(attr))?.slice(5) ?? '/';
          const key = name + ':' + path;
          if (pair.endsWith('=') || attrs.includes('Max-Age=0')) this.cookies.delete(key);
          else this.cookies.set(key, { name, pair, path });
        }
        const chunks: Buffer[] = [];
        response.on('data', (chunk: Buffer) => chunks.push(chunk));
        response.on('error', reject);
        response.on('end', () => {
          const html = Buffer.concat(chunks).toString();
          resolve({ status: response.statusCode!, headers: response.headers, html, json: () => JSON.parse(html) });
        });
      });
      request.on('error', reject);
      request.setTimeout(5000, () => request.destroy(new Error('Front door request timed out')));
      request.end(body);
    });
  }

  postJson(target: string, data: object, headers: Fields = {}) {
    // Keep registration and RPC on the same TLS transport as the browser requests.
    const body = JSON.stringify(data);
    return this.request(target, 'POST', undefined, {
      ...headers, 'content-type': 'application/json',
    }, body);
  }
}

type Reply = Awaited<ReturnType<Browser['request']>>;
type Tokens = { access_token: string; refresh_token: string };

export function submit(browser: Browser, page: Reply, path: string, fields: Fields, origin = 'null') {
  const form = page.html.match(/<form\b[^>]*>[\s\S]*?<\/form>/g)
    ?.find((form) => form.startsWith(`<form method="post" action="${path}"`));
  assert.ok(form, 'expected form at ' + path);
  const hidden = Object.fromEntries(Array.from(
    form.matchAll(/<input type="hidden" name="([^"]+)" value="([^"]+)">/g),
    ([, name, value]) => [name, value],
  ));
  assert.ok(hidden.form_token, 'expected a form token at ' + path);
  return browser.request(path, 'POST', { ...hidden, ...fields }, { origin });
}

export function begin(browser: Browser, origin: string, clientId: string, redirect = callback, resource = true) {
  const verifier = opaque();
  const state = opaque();
  const query = new URLSearchParams({
    client_id: clientId, redirect_uri: redirect, response_type: 'code', scope: 'account', state,
    code_challenge: createHash('sha256').update(verifier).digest('base64url'), code_challenge_method: 'S256',
  });
  if (resource) query.set('resource', origin + '/mcp');
  const response = browser.request('/auth?' + query);
  async function page() {
    const reply = await response;
    assert.equal(reply.status, 303);
    assert.ok(reply.headers.location, 'expected a sign-in location');
    const target = new URL(reply.headers.location, origin);
    assert.equal(target.pathname, '/signin');
    assert.ok(target.searchParams.get('request'));
    const page = await browser.request(target.href);
    assert.equal(page.status, 200);
    return page;
  }
  return { verifier, state, clientId, redirect, response, page };
}
type Flow = ReturnType<typeof begin>;

export function signin(browser: Browser, page: Reply, customer: Customer, password = customer.password) {
  return submit(browser, page, '/signin', { username: customer.username, password });
}

function returned(reply: Reply, flow: Flow, origin: string) {
  assert.equal(reply.status, 303);
  assert.ok(reply.headers.location, 'expected an authorization callback');
  const target = new URL(reply.headers.location);
  assert.equal(target.origin + target.pathname, flow.redirect);
  assert.ok(target.searchParams.get('state') === flow.state, 'callback state matches');
  assert.equal(target.searchParams.get('iss'), origin);
  return target.searchParams;
}

export async function approve(browser: Browser, page: Reply, flow: Flow, origin: string) {
  const reply = await submit(browser, page, '/approve', { action: 'approve' });
  const code = returned(reply, flow, origin).get('code');
  assert.ok(code, 'approval returned a code');
  const exchange = await browser.request('/token', 'POST', {
    grant_type: 'authorization_code', code, code_verifier: flow.verifier,
    client_id: flow.clientId, redirect_uri: flow.redirect, resource: origin + '/mcp',
  });
  assert.equal(exchange.status, 200);
  const tokens = exchange.json() as Tokens;
  assert.ok(tokens.access_token && tokens.refresh_token, 'exchange issued access and refresh');
  return { ...tokens, code };
}

export function call(browser: Browser, token: string) {
  const method = 'tools/call';
  const name = 'get_my_account';
  const revision = '2026-07-28';
  return browser.postJson('/mcp', {
    jsonrpc: '2.0', id: 1, method,
    params: { name, arguments: {}, _meta: {
      'io.modelcontextprotocol/protocolVersion': revision,
      'io.modelcontextprotocol/clientInfo': { name: 'sign-in-test', version: '1.0.0' },
      'io.modelcontextprotocol/clientCapabilities': {},
    } },
  }, {
    'mcp-protocol-version': revision, 'mcp-method': method, 'mcp-name': name,
    accept: 'application/json, text/event-stream', authorization: 'Bearer ' + token,
  });
}

export async function fixture(t: TestContext) {
  const tls = tlsDirectory(t);
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const origin = 'https://127.0.0.1:' + await loopbackPort();
  const config = loadConfig({
    ...ok, PUBLIC_URL: origin, BRIDGE_URL: stub.url, TLS_CERT_FILE: tls.cert, TLS_KEY_FILE: tls.key,
    DATA_DIR: join(tls.dir, 'store'), BENCH_TOKEN: opaque(),
  });
  const door = await startFrontDoor(config);
  let closing: Promise<void> | undefined;
  const close = () => closing ??= door.close();
  t.after(close);
  const browser = new Browser(origin, tls.ca);

  async function register(redirects = [callback]) {
    const reply = await browser.postJson('/reg', {
      client_name: 'Fittings test app', redirect_uris: redirects, token_endpoint_auth_method: 'none',
      grant_types: ['authorization_code', 'refresh_token'], response_types: ['code'],
    });
    assert.equal(reply.status, 201, reply.status === 201 ? undefined : reply.json().error_description);
    return reply.json().client_id as string;
  }

  async function issue(client: string, customer: Customer, redirect = callback, jar = new Browser(origin, tls.ca)) {
    const flow = begin(jar, origin, client, redirect);
    return approve(jar, await signin(jar, await flow.page(), customer), flow, origin);
  }

  return { tls, stub, config, origin, door: { ...door, close }, browser, register, issue, a: stub.customers[0], b: stub.customers[1] };
}

// Characters a customer's address could carry that JavaScript's trim() keeps or removes.
export const paddings = ['\u0085', '\u00a0', '\u200b', '\t', '\n'];
export const codePoint = (value: string) => 'U+' + value.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0');
export const shown = (value: string) => value.replace(/[^\x21-\x7e]/gu, (character) => '<' + codePoint(character) + '>');

// Records every identifier or email the door sends to the bridge, then lets the stub business
// see it after `adjust`, which stands in for the business's own handling.
export function watchBridge(t: TestContext, adjust = (value: string) => value) {
  const seen: string[] = [];
  const prototype = BridgeClient.prototype;
  const { verifyPassword, deliverCode, resolveCustomer } = prototype;
  t.mock.method(prototype, 'verifyPassword', function (this: BridgeClient, identifier: string, password: string) {
    seen.push(identifier);
    return verifyPassword.call(this, adjust(identifier), password);
  });
  t.mock.method(prototype, 'deliverCode', function (this: BridgeClient, email: string, code: string, minutes: number) {
    seen.push(email);
    return deliverCode.call(this, adjust(email), code, minutes);
  });
  t.mock.method(prototype, 'resolveCustomer', function (this: BridgeClient, email: string) {
    seen.push(email);
    return resolveCustomer.call(this, adjust(email));
  });
  return seen;
}

// A business whose own code strips surrounding whitespace and format characters and ignores case,
// as real code may (Go's strings.TrimSpace strips U+0085, which JavaScript's trim() keeps).
export const lenientBusiness = (t: TestContext) => watchBridge(t,
  (value) => value.replace(/^[\p{White_Space}\p{Cf}]+|[\p{White_Space}\p{Cf}]+$/gu, '').toLowerCase());

// Variants of a stub address that fold to it under NFKC and lower-casing.
export const variants = (address: string) => [
  address.replace(/^./, (first) => first.toUpperCase()).replace(/@./, (at) => at.toUpperCase()),
  address.replace('c', 'ｃ'),
];

function account(reply: Reply) {
  assert.equal(reply.status, 200);
  return reply.json().result.structuredContent.customer_id;
}

if (import.meta.main) {
  test('remembered browser still needs one Approve, and the request names no account before it', async (t) => {
    const { browser, origin, config, register, issue, a } = await fixture(t);
    const client = await register();
    await issue(client, a, callback, browser);
    const flow = begin(browser, origin, client);
    const page = await flow.page();
    assert.match(page.html, /Approve as customer-a@example\.test/);
    assert.ok(!new URL((await flow.response).headers.location!, origin).searchParams.has('code'));
    const grants = await new FileStore(config.dataDir).grantsFor(a.id);
    assert.equal(grants.length, 1, 'the second request has no grant before approval');
    assert.equal(account(await call(browser, (await approve(browser, page, flow, origin)).access_token)), a.id);
  });

  test("switch then approve as B gives B a token and leaves A's token working", async (t) => {
    const { browser, origin, register, issue, a, b } = await fixture(t);
    const client = await register();
    const first = await issue(client, a, callback, browser);
    const flow = begin(browser, origin, client);
    const switched = await submit(browser, await flow.page(), '/approve', { action: 'switch' });
    const second = await approve(browser, await signin(browser, switched, b), flow, origin);
    assert.equal(account(await call(browser, first.access_token)), a.id);
    assert.equal(account(await call(browser, second.access_token)), b.id);
  });

  test('deny returns to the app with error=access_denied and iss', async (t) => {
    const { browser, origin, register, a } = await fixture(t);
    const flow = begin(browser, origin, await register());
    const page = await signin(browser, await flow.page(), a);
    const reply = await submit(browser, page, '/approve', { action: 'deny' });
    const params = returned(reply, flow, origin);
    assert.equal(params.get('error'), 'access_denied');
    assert.equal(params.has('code'), false);
  });

  test('authorization 303 carries the checker form and the browser can cancel from the GET page', async (t) => {
    const { browser, origin, register } = await fixture(t);
    const flow = begin(browser, origin, await register());
    const redirect = await flow.response;
    assert.equal(redirect.status, 303);
    assert.match(redirect.html, /<form method="post" action="\/signin">/);
    assert.match(redirect.html, /name="request" value="[^"]+"/);
    assert.match(redirect.html, /name="form_token" value="[^"]+"/);
    const reply = await submit(browser, await flow.page(), '/approve', { action: 'deny' });
    const params = returned(reply, flow, origin);
    assert.equal(params.get('error'), 'access_denied');
    assert.equal(params.has('code'), false);
  });

  test('the sign-in form accepts a browser Origin of null and still requires the cookie and token', async (t) => {
    const { browser, tls, origin, register, a } = await fixture(t);
    const page = await begin(browser, origin, await register()).page();
    const fields = { username: a.username, password: a.password };
    assert.equal((await submit(browser, page, '/signin', fields, 'https://foreign.example')).status, 403);
    assert.equal((await submit(browser, page, '/signin', { ...fields, form_token: 'incorrect' })).status, 403);
    const stranger = new Browser(origin, tls.ca);
    assert.match((await submit(stranger, page, '/signin', fields)).html, /Start again from your assistant/);
    const signedIn = await signin(browser, page, a);
    assert.equal(signedIn.status, 200);
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);
  });

  test('approve page shows the return host, the account on the button, the operations, and refuses framing', async (t) => {
    const { browser, origin, register, a } = await fixture(t);
    const redirect = 'https://claude.ai/api/mcp/auth_callback';
    const flow = begin(browser, origin, await register([redirect]), redirect);
    const page = await signin(browser, await flow.page(), a);
    assert.match(page.html, /claude\.ai/);
    assert.match(page.html, /<button[^>]*>Approve as customer-a@example\.test<\/button>/);
    for (const tool of ['get_capabilities', 'get_my_account', 'list_my_bookings']) assert.ok(page.html.includes(tool));
    assert.match(String(page.headers['content-security-policy'] ?? ''), /frame-ancestors 'none'/);
    assert.equal(page.headers['referrer-policy'], 'no-referrer');
    assert.equal(page.headers['cache-control'], 'no-store');
    assert.match(page.headers['set-cookie']?.find((cookie) => cookie.startsWith('__Host-aw_page=')) ?? '',
      /Path=\/; Secure; HttpOnly; SameSite=Lax/);
  });

  async function captureLogs(run: () => Promise<void>) {
    const log = tLog();
    try { await run(); } finally { log.restore(); }
    return log.lines;
  }

  function tLog() {
    const lines: string[] = [];
    const write = process.stdout.write;
    process.stdout.write = (chunk: string | Uint8Array) => {
      lines.push(String(chunk));
      return true;
    };
    return { lines, restore: () => { process.stdout.write = write; } };
  }

  test('five wrong passwords lock the identifier for the window; the password is in no log line', async (t) => {
    const { browser, origin, register, a, b } = await fixture(t);
    let page = await begin(browser, origin, await register()).page();
    const wrong = opaque();
    const lines = await captureLogs(async () => {
      for (let attempt = 0; attempt < 5; attempt++) {
        page = await signin(browser, page, a, wrong);
        assert.equal(page.status, 401);
      }
      const locked = await signin(browser, page, a);
      assert.equal(locked.status, 429);
      assert.match(locked.html, /too many|try again in/i);
      assert.match((await signin(browser, page, b)).html, /Approve as customer-b@example\.test/);
    });
    assert.ok(lines.length > 0);
    assert.ok(lines.every((line) => !line.includes(wrong) && !line.includes(a.password)));
  });

  test('after five wrong passwords, the right password with a padded address is refused like a wrong one and reaches no bridge', async (t) => {
    const { browser, origin, register, a } = await fixture(t);
    const seen = lenientBusiness(t);
    let page = await begin(browser, origin, await register()).page();
    for (let attempt = 0; attempt < 5; attempt++) {
      page = await signin(browser, page, a, opaque());
      assert.equal(page.status, 401);
    }
    const visible = (reply: Reply) => reply.html.replace(/<input type="hidden"[^>]*>/g, '');
    seen.length = 0;
    const results = [];
    for (const padding of paddings) {
      const reply = await submit(browser, page, '/signin', { username: a.username + padding, password: a.password });
      results.push({ padding: codePoint(padding), status: reply.status, samePage: visible(reply) === visible(page) });
    }
    assert.deepEqual(results, paddings.map((padding) => ({ padding: codePoint(padding), status: 401, samePage: true })));
    assert.deepEqual(seen.map(shown), [], 'no padded address reached the bridge');
    assert.equal((await signin(browser, page, a)).status, 429);
  });

  test('a fullwidth-letter variant of the address shares its password window', async (t) => {
    const { browser, origin, register, a } = await fixture(t);
    const seen = lenientBusiness(t);
    let page = await begin(browser, origin, await register()).page();
    for (let attempt = 0; attempt < 5; attempt++) {
      page = await signin(browser, page, a, opaque());
      assert.equal(page.status, 401);
    }
    seen.length = 0;
    const fullwidth = a.username.replace('c', '\uff43');
    const reply = await submit(browser, page, '/signin', { username: fullwidth, password: a.password });
    assert.equal(reply.status, 429);
    assert.match(reply.html, /Too many attempts/);
    assert.deepEqual(seen, []);
  });

  test('capital and fullwidth variants reach the bridge as the folded address and lock the plain address', async (t) => {
    const { tls, origin, register, a } = await fixture(t);
    const seen = watchBridge(t);
    const client = await register();
    for (const variant of variants(a.username)) {
      const jar = new Browser(origin, tls.ca);
      const page = await submit(jar, await begin(jar, origin, client).page(), '/signin',
        { username: variant, password: a.password });
      assert.match(page.html, /Approve as customer-a@example\.test/, shown(variant));
    }
    assert.deepEqual(seen.map(shown), [a.username, a.username]);
    const jar = new Browser(origin, tls.ca);
    let page = await begin(jar, origin, client).page();
    for (let attempt = 0; attempt < 5; attempt++) {
      page = await submit(jar, page, '/signin', { username: variants(a.username)[attempt % 2], password: opaque() });
      assert.equal(page.status, 401);
    }
    assert.equal((await signin(jar, page, a)).status, 429);
  });

  test('password attempts cannot add counts to the code windows', async (t) => {
    const { browser, origin, register, stub, a } = await fixture(t);
    const client = await register();
    let page = await begin(browser, origin, client).page();
    for (const kind of ['code-send', 'code-verify']) {
      for (let attempt = 0; attempt < 5; attempt++) {
        page = await submit(browser, page, '/signin', { username: kind + '\0' + a.username, password: opaque() });
        assert.equal(page.status, 401);
      }
    }
    let codePage = await begin(browser, origin, client).page();
    for (let send = 0; send < 6; send++) {
      codePage = await submit(browser, codePage, '/signin', { username: a.username, action: 'send-code' });
      assert.equal(codePage.status, 200, 'send ' + (send + 1));
    }
    const code = stub.mailbox.at(-1)?.subject.slice(-6) ?? '';
    const signedIn = await submit(browser, codePage, '/signin', { username: a.username, code });
    assert.equal(signedIn.status, 200);
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);
  });

  test('bridge_down_signin_says_try_later', async (t) => {
    const { browser, origin, register, stub, a } = await fixture(t);
    const page = await begin(browser, origin, await register()).page();
    stub.setFailure(500);
    const failure = await signin(browser, page, a);
    assert.match(failure.html, /try again shortly/i);
    assert.doesNotMatch(failure.html, /incorrect/i);
  });

  test('two_pending_requests_bind_separately', async (t) => {
    const { browser, origin, register, a, b } = await fixture(t);
    const client = await register();
    const first = begin(browser, origin, client);
    const firstPage = await first.page();
    const second = begin(browser, origin, client);
    const secondPage = await second.page();
    const firstToken = await approve(browser, await signin(browser, firstPage, a), first, origin);
    const secondToken = await approve(browser, await signin(browser, secondPage, b), second, origin);
    assert.equal(account(await call(browser, firstToken.access_token)), a.id);
    assert.equal(account(await call(browser, secondToken.access_token)), b.id);
  });

  test('missing_resource_is_invalid_target_and_logged', async (t) => {
    const { browser, origin, register } = await fixture(t);
    const client = await register();
    const lines = await captureLogs(async () => {
      const flow = begin(browser, origin, client, callback, false);
      const reply = await flow.response;
      assert.equal(new URL(reply.headers.location!).searchParams.get('error'), 'invalid_target');
    });
    assert.ok(lines.map((line) => JSON.parse(line)).some((line) =>
      line.outcome === 'invalid_target' && line.redirect_host === '127.0.0.1'));
  });

  test('refresh rotates for a Claude client and not for a Google-only client; a reused rotated token is invalid_grant', async (t) => {
    const { browser, origin, register, issue, a } = await fixture(t);
    for (const [redirect, rotates] of [
      ['https://claude.ai/api/mcp/auth_callback', true], [google, false],
    ] as const) {
      const client = await register([redirect]);
      const original = await issue(client, a, redirect);
      const refresh = () => browser.request('/token', 'POST', {
        client_id: client, grant_type: 'refresh_token', refresh_token: original.refresh_token, resource: origin + '/mcp',
      });
      const refreshed = await refresh();
      assert.equal(refreshed.status, 200);
      const replacement = refreshed.json().refresh_token;
      assert.ok(rotates ? !!replacement && replacement !== original.refresh_token
        : replacement === undefined || replacement === original.refresh_token);
      const reuse = await refresh();
      assert.equal(reuse.status, rotates ? 400 : 200);
      if (rotates) assert.equal(reuse.json().error, 'invalid_grant');
    }
  });

  test('revoke endpoint, /connections disconnect and /admin/revoke each make the next call 401', async (t) => {
    const { browser, origin, register, issue, a } = await fixture(t);
    const client = await register();
    const byToken = await issue(client, a, callback, browser);
    assert.equal((await browser.request('/revoke', 'POST', {
      client_id: client, token: byToken.refresh_token, token_type_hint: 'refresh_token',
    })).status, 200);
    assert.equal((await call(browser, byToken.access_token)).status, 401);

    const next = begin(browser, origin, client);
    const byClient = await approve(browser, await next.page(), next, origin);
    const connections = await browser.request('/connections');
    assert.match(connections.html, /127\.0\.0\.1/);
    assert.equal((await submit(browser, connections, '/connections', { action: 'disconnect', client_id: client })).status, 200);
    assert.equal((await call(browser, byClient.access_token)).status, 401);

    const last = begin(browser, origin, client);
    const byCustomer = await approve(browser, await last.page(), last, origin);
    assert.equal((await browser.postJson('/admin/revoke', { customer_id: a.id }, {
      authorization: 'Bearer ' + secret,
    })).status, 200);
    assert.equal((await call(browser, byCustomer.access_token)).status, 401);
  });

  test('administrative withdrawal signs out every browser for that customer and bars pending approval', async (t) => {
    const { browser, origin, tls, register, issue, a, b } = await fixture(t);
    const client = await register();
    const second = new Browser(origin, tls.ca);
    const other = new Browser(origin, tls.ca);
    const byCustomer = await issue(client, a, callback, browser);
    await issue(client, a, callback, second);
    await issue(client, b, callback, other);
    const pending = begin(browser, origin, client);
    const cached = await pending.page();
    assert.match(cached.html, /Approve as customer-a@example\.test/);

    const revoked = await browser.postJson('/admin/revoke', { customer_id: a.id }, {
      authorization: 'Bearer ' + secret,
    });
    assert.equal(revoked.status, 200);
    assert.equal((await call(browser, byCustomer.access_token)).status, 401);
    const reopened = await pending.page();
    const previousApproval = await submit(browser, cached, '/approve', { action: 'approve' });
    assert.equal(previousApproval.headers.location, undefined, 'the old form cannot return a code');
    assert.doesNotMatch(reopened.html, /Approve as/);

    for (const jar of [browser, second]) {
      const page = await begin(jar, origin, client).page();
      assert.doesNotMatch(page.html, /Approve as/);
      assert.match(page.html, /<form method="post" action="\/signin">/);
    }
    assert.match((await begin(other, origin, client).page()).html, /Approve as customer-b@example\.test/);
    const fresh = await issue(client, a, callback, browser);
    assert.equal(account(await call(browser, fresh.access_token)), a.id);
  });

  test('Connections signs in a signed-out browser and lists its grants without issuing another', async (t) => {
    const { browser, origin, config, register, issue, a } = await fixture(t);
    const client = await register();
    const existing = await issue(client, a);
    const page = await browser.request('/connections');
    assert.equal(page.status, 200);
    assert.match(page.html, /<h1>Connections<\/h1>/);
    const fields = { username: a.username, password: a.password };
    assert.equal((await submit(browser, page, '/connections', fields, 'https://foreign.example')).status, 403);
    assert.equal((await submit(browser, page, '/connections', { ...fields, form_token: 'incorrect' })).status, 403);
    const signedIn = await submit(browser, page, '/connections', fields);
    assert.equal(signedIn.status, 303);
    assert.ok(signedIn.headers.location);
    assert.equal(new URL(signedIn.headers.location, origin).href, origin + '/connections');
    const connections = await browser.request(signedIn.headers.location);
    assert.equal(connections.status, 200);
    assert.match(connections.html, /127\.0\.0\.1/);
    assert.match(connections.html, /value="disconnect"/);
    assert.deepEqual((await new FileStore(config.dataDir).grantsFor(a.id)).map((grant) => grant.clientId), [client]);
    assert.equal(account(await call(browser, existing.access_token)), a.id);
  });

  test('Connections and authorization sign-in share the five-attempt password limit', async (t) => {
    const { browser, origin, register, a } = await fixture(t);
    let signinPage = await begin(browser, origin, await register()).page();
    let connectionsPage = await browser.request('/connections');
    const wrong = opaque();
    const atConnections = (page: Reply, password: string) =>
      submit(browser, page, '/connections', { username: a.username, password });
    for (let attempt = 0; attempt < 2; attempt++) {
      signinPage = await signin(browser, signinPage, a, wrong);
      assert.equal(signinPage.status, 401);
    }
    for (let attempt = 0; attempt < 3; attempt++) {
      connectionsPage = await atConnections(connectionsPage, wrong);
      assert.equal(connectionsPage.status, 401);
      assert.match(connectionsPage.html, /Incorrect identifier or password/);
    }
    for (const locked of [await signin(browser, signinPage, a), await atConnections(connectionsPage, a.password)]) {
      assert.equal(locked.status, 429);
      assert.match(locked.html, /Too many attempts/);
    }
  });

  test('website sign-out analogue: clearing the page cookie ends no grant', async (t) => {
    const { browser, register, issue, a } = await fixture(t);
    const token = (await issue(await register(), a, callback, browser)).access_token;
    assert.ok(browser.pageCookie());
    browser.clear();
    assert.equal(account(await call(browser, token)), a.id);
  });
}
