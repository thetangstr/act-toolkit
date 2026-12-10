// Each assistant's documented OAuth flow, played end to end on loopback against the front door,
// the stub business and the desk on its Shopmonkey fake. Each profile's comment names the public document it
// follows; the two todo tests at the end are known gaps.
// Nothing here leaves 127.0.0.1: ChatGPT's client document is a loopback copy of its published fields.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:https';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';
import { Browser, loopbackPort, opaque, signin, submit, tlsDirectory } from './signin.test.ts';

const bundledDesk = fileURLToPath(new URL('../../../desk', import.meta.url));
const deskRepo = process.env.ACT_DESK_REPO ?? (existsSync(join(bundledDesk, 'actdesk')) ? bundledDesk : undefined);
const business = 'tires';

type Profile = {
  // How the client finds the resource metadata: fetch the root well-known URL, or read it from a 401 challenge.
  discovery: 'root' | 'challenge';
  registration: 'cimd' | 'dcr';
  redirect: string;
  // 'advertised': the resource's scopes plus every OIDC scope the authorization server advertises (ChatGPT).
  scope: string;
  userAgent: string;
  resourceOnAuthorize: boolean;
  resourceOnToken: boolean;
  // Google asks for the same refresh token back on refresh (no rotation).
  sameRefreshToken: boolean;
};

// developers.openai.com/plugins/build/auth.md: stable redirect when the server returns `iss`; `resource` on
// authorize and token; S256 advertised; advertised OIDC scopes requested by default; CIMD preferred.
const chatgpt: Omit<Profile, 'registration'> = {
  discovery: 'root', redirect: 'https://chatgpt.com/connector_platform_oauth_redirect',
  scope: 'advertised', userAgent: 'openai-mcp/1.0.0',
  resourceOnAuthorize: true, resourceOnToken: true, sameRefreshToken: false,
};
// developers.google.com/connected-apps/mcp/oauth: RFC 9728 then RFC 8414, a registration_endpoint, PKCE,
// redirects under oauth-redirect.googleusercontent.com/r/, and the same refresh token returned on refresh.
// Whether Gemini sends `resource` is not documented; MCP 2025-11-25, which Google supports, requires it.
const gemini: Profile = {
  discovery: 'root', registration: 'dcr', redirect: 'https://oauth-redirect.googleusercontent.com/r/bench-project',
  scope: 'account', userAgent: 'Google', resourceOnAuthorize: true, resourceOnToken: true, sameRefreshToken: true,
};
// Muse documents nothing for custom connectors. On Dec 4 its agent wrote its own client (Python-urllib) in
// its workspace. This profile is the MCP authorization spec's baseline client; its redirect host is unknown.
const muse: Profile = {
  discovery: 'challenge', registration: 'dcr', redirect: 'https://muse-callback.example.test/oauth/callback',
  scope: 'account', userAgent: 'Python-urllib/3.12', resourceOnAuthorize: true, resourceOnToken: true,
  sameRefreshToken: false,
};

function python(t: TestContext, work: string, env: Record<string, string>, ...args: string[]) {
  const child = spawn('python3', ['-B', ...args], {
    cwd: work, env: { ...process.env, ...env, PYTHONPATH: deskRepo! }, stdio: ['ignore', 'pipe', 'pipe'],
  });
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      child.kill();
      await once(child, 'exit');
    }
  });
  return child;
}

async function announced(child: ReturnType<typeof python>, pattern: RegExp) {
  let errors = '';
  child.stderr.setEncoding('utf8').on('data', (chunk) => { errors += chunk; });
  const timer = setTimeout(() => child.kill(), 15_000);
  try {
    for await (const line of createInterface({ input: child.stdout })) {
      const match = pattern.exec(line);
      if (match) return match[1];
    }
  } finally {
    clearTimeout(timer);
  }
  assert.fail(`process stopped before announcing itself: ${errors.slice(-500)}`);
}

// The desk in guest mode on its own Shopmonkey fake, as in desk-e2e.test.ts.
async function startDesk(t: TestContext, work: string, doorSecret: string) {
  const fakeToken = randomBytes(24).toString('base64url');
  const env = { O1_SHOPMONKEY_TOKEN: fakeToken, O1_FRONT_DOOR_SECRET: doorSecret };
  const fake = python(t, work, env, '-m', 'actdesk.testing.shopmonkey_fake', '--token-env', 'O1_SHOPMONKEY_TOKEN');
  const fakeUrl = await announced(fake, /(http:\/\/127\.0\.0\.1:\d+)/);
  const week = Object.fromEntries(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map((d) => [d, ['08:00', '17:00']]));
  writeFileSync(join(work, 'desk.json'), JSON.stringify({
    business_name: 'Test Tires', zone: 'America/Chicago', services_wording: {}, staff_names: {},
    rules_text: "Give us a day's notice.", payment_text: 'Pay at the shop.', notice_minutes: 60,
    identity: { kind: 'guest', front_door_secret_env: 'O1_FRONT_DOOR_SECRET', front_door_business: business },
    customers: 'create', smtp: null, approval_routes: ['relayed_yes'], request_id_meta_key: null,
    state_dir: join(work, 'state'), listen: { host: '127.0.0.1', port: await loopbackPort() }, extensions: null,
    adapter: { module: 'actdesk.adapters.shopmonkey:Shopmonkey', settings: {
      token_env: 'O1_SHOPMONKEY_TOKEN', base_url: fakeUrl, zone: 'America/Chicago', bays: 1, hours: week,
      slot_minutes: 30, service_minutes: {}, lock_file: join(work, 'write.lock') } },
  }), { mode: 0o600 });
  const desk = python(t, work, env, '-m', 'actdesk', '--settings', join(work, 'desk.json'));
  return announced(desk, /Desk listening on (http:\/\/127\.0\.0\.1:\d+)\/mcp/);
}

// A loopback HTTPS host for client metadata documents, with ChatGPT's published fields
// (https://chatgpt.com/oauth/client.json, read 2026-12-08) under a loopback client_id.
async function documentHost(t: TestContext, tls: ReturnType<typeof tlsDirectory>) {
  const port = await loopbackPort();
  const base = `https://127.0.0.1:${port}`;
  const clientId = base + '/oauth/client.json';
  const fetched: string[] = [];
  const server = createServer({ cert: tls.ca, key: readFileSync(tls.key) }, (request, response) => {
    fetched.push(request.url ?? '');
    if (request.method === 'GET' && request.url === '/oauth/client.json') {
      response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({
        client_id: clientId, client_uri: 'https://chatgpt.com/',
        redirect_uris: ['https://chatgpt.com/connector_platform_oauth_redirect'], client_name: 'ChatGPT',
        logo_uri: 'https://persistent.oaistatic.com/sonic/misc/openai-logo.png',
        token_endpoint_auth_method: 'private_key_jwt', token_endpoint_auth_methods_supported: ['none', 'private_key_jwt'],
        grant_types: ['authorization_code', 'refresh_token', 'urn:ietf:params:oauth:grant-type:jwt-bearer'],
        response_types: ['code'], token_endpoint_auth_signing_alg: 'RS256', jwks_uri: base + '/oauth/jwks.json',
      }));
    } else if (request.method === 'GET' && request.url === '/oauth/jwks.json') {
      response.writeHead(200, { 'content-type': 'application/json' }).end('{"keys":[]}');
    } else {
      response.writeHead(404).end();
    }
  });
  server.listen(port, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve())));
  return { clientId, fetched };
}

async function bench(t: TestContext, env: Record<string, string> = {}) {
  const tls = tlsDirectory(t);
  const work = mkdtempSync(join(tmpdir(), 'aw-o1-'));
  t.after(() => rmSync(work, { recursive: true, force: true }));
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const deskEnv: Record<string, string> = {};
  if (deskRepo) {
    const doorSecret = randomBytes(32).toString('base64url');
    const desks = join(work, 'desks.json');
    writeFileSync(desks, JSON.stringify({ [business]: {
      name: 'Test Tires', url: await startDesk(t, work, doorSecret), secret_env: 'TIRES_DESK_SECRET' } }));
    Object.assign(deskEnv, { DESKS: desks, TIRES_DESK_SECRET: doorSecret });
  }
  const origin = 'https://127.0.0.1:' + await loopbackPort();
  const door = await startFrontDoor(loadConfig({
    ...ok, PUBLIC_URL: origin, BRIDGE_URL: stub.url, TLS_CERT_FILE: tls.cert, TLS_KEY_FILE: tls.key,
    DATA_DIR: join(tls.dir, 'store'), BENCH_TOKEN: opaque(), ...deskEnv, ...env,
  }));
  t.after(door.close);
  return { tls, stub, origin, customer: stub.customers[0], documents: await documentHost(t, tls) };
}

type Bench = Awaited<ReturnType<typeof bench>>;

function rpc(browser: Browser, profile: Profile, method: string, params: object, token?: string) {
  return browser.postJson('/mcp', { jsonrpc: '2.0', id: 1, method, params }, {
    accept: 'application/json, text/event-stream', 'mcp-protocol-version': '2025-11-25', 'user-agent': profile.userAgent,
    ...(token ? { authorization: 'Bearer ' + token } : {}),
  });
}

function result(reply: Awaited<ReturnType<typeof rpc>>) {
  assert.equal(reply.status, 200, reply.html.slice(0, 300));
  const data = reply.headers['content-type']?.includes('text/event-stream')
    ? reply.html.split(/\r?\n/).find((line) => line.startsWith('data:'))!.slice(5) : reply.html;
  return JSON.parse(data).result;
}

function challengeUrl(header: string | undefined) {
  const url = /resource_metadata="([^"]+)"/.exec(header ?? '')?.[1];
  assert.ok(url, 'the 401 names the resource metadata: ' + header);
  return url;
}

// Discover, register, authorize with PKCE, sign in, approve, exchange, use, refresh, and be refused after revocation.
async function connect(t: TestContext, { tls, origin, customer, documents }: Bench, profile: Profile) {
  const browser = new Browser(origin, tls.ca);
  const resource = origin + '/mcp';

  // 1. Protected resource metadata (RFC 9728).
  let prmUrl = origin + '/.well-known/oauth-protected-resource';
  if (profile.discovery === 'challenge') {
    const unsigned = await rpc(browser, profile, 'tools/call', { name: 'get_my_account', arguments: {} });
    assert.equal(unsigned.status, 401);
    prmUrl = challengeUrl(unsigned.headers['www-authenticate'] as string);
  }
  const prm = (await browser.request(prmUrl)).json();
  assert.equal(prm.resource, resource);
  const issuer = prm.authorization_servers[0];
  assert.equal(issuer, origin);

  // 2. Authorization server metadata (RFC 8414 first, as Google documents).
  const asm = await browser.request('/.well-known/oauth-authorization-server');
  assert.equal(asm.status, 200);
  const as = asm.json();
  assert.equal(as.issuer, issuer);
  assert.ok(as.code_challenge_methods_supported.includes('S256'), 'S256 advertised');
  assert.ok(as.response_types_supported.includes('code'));
  assert.equal(as.authorization_response_iss_parameter_supported, true, 'RFC 9207 iss advertised');
  assert.ok(as.token_endpoint_auth_methods_supported.includes('none'));

  // 3. Client identity: a client metadata document, or dynamic registration (RFC 7591).
  let clientId: string;
  if (profile.registration === 'cimd') {
    assert.equal(as.client_id_metadata_document_supported, true);
    clientId = documents.clientId;
  } else {
    assert.ok(as.registration_endpoint, 'registration_endpoint advertised');
    const registered = await browser.postJson(new URL(as.registration_endpoint).pathname, {
      client_name: 'Assistant under test', redirect_uris: [profile.redirect], token_endpoint_auth_method: 'none',
      grant_types: ['authorization_code', 'refresh_token'], response_types: ['code'],
    });
    assert.equal(registered.status, 201, registered.html);
    clientId = registered.json().client_id;
  }

  // 4. Authorization request with S256 PKCE, then the stub customer signs in and approves.
  const oidcScopes = ['openid', 'profile', 'email', 'address', 'phone', 'offline_access'];
  const scope = profile.scope !== 'advertised' ? profile.scope : [...new Set([...prm.scopes_supported,
    ...as.scopes_supported.filter((name: string) => oidcScopes.includes(name))])].join(' ');
  const verifier = opaque();
  const state = opaque();
  const query = new URLSearchParams({
    response_type: 'code', client_id: clientId, redirect_uri: profile.redirect, scope, state,
    code_challenge: createHash('sha256').update(verifier).digest('base64url'), code_challenge_method: 'S256',
  });
  if (profile.resourceOnAuthorize) query.set('resource', resource);
  const start = await browser.request(new URL(as.authorization_endpoint).pathname + '?' + query);
  assert.equal(start.status, 303, start.html.slice(0, 300));
  const signinUrl = new URL(start.headers.location!, origin);
  assert.equal(signinUrl.pathname, '/signin', 'authorization goes to sign-in, not back with an error: ' + signinUrl.href);
  const approvePage = await signin(browser, await browser.request(signinUrl.href), customer);
  const back = await submit(browser, approvePage, '/approve', { action: 'approve' });
  assert.equal(back.status, 303);
  assert.ok(!back.headers.location!.startsWith('/'), 'Approve returns to the assistant, not to ' + back.headers.location);
  const callback = new URL(back.headers.location!);
  assert.equal(callback.origin + callback.pathname, profile.redirect);
  assert.equal(callback.searchParams.get('state'), state);
  assert.equal(callback.searchParams.get('iss'), issuer, 'the callback carries iss (RFC 9207)');
  const code = callback.searchParams.get('code');
  assert.ok(code, 'approval returned a code');

  // 5. Code exchange: a public client (`none` is the only method in common with ChatGPT's document).
  const tokenPath = new URL(as.token_endpoint).pathname;
  const tokenRequest = (fields: Record<string, string>) => browser.request(tokenPath, 'POST', {
    ...fields, client_id: clientId, ...(profile.resourceOnToken ? { resource } : {}),
  });
  const exchanged = await tokenRequest({
    grant_type: 'authorization_code', code, code_verifier: verifier, redirect_uri: profile.redirect,
  });
  assert.equal(exchanged.status, 200, exchanged.html);
  const tokens = exchanged.json();
  assert.equal(tokens.token_type, 'Bearer');
  assert.ok(Number.isInteger(tokens.expires_in) && tokens.expires_in > 0, 'expires_in');
  assert.ok(tokens.access_token && tokens.refresh_token, 'access and refresh tokens issued');

  // 6. Through the front door: initialize, tools/list, a bridge read and, with the desk, a desk read.
  const init = result(await rpc(browser, profile, 'initialize', {
    protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'assistant-under-test', version: '1.0.0' },
  }, tokens.access_token));
  assert.ok(init.serverInfo);
  const names = result(await rpc(browser, profile, 'tools/list', {}, tokens.access_token)).tools
    .map((tool: { name: string }) => tool.name);
  assert.ok(names.includes('get_my_account'));
  const account = (token: string) => rpc(browser, profile, 'tools/call', { name: 'get_my_account', arguments: {} }, token);
  assert.equal(result(await account(tokens.access_token)).structuredContent.customer_id, customer.id);
  if (deskRepo) {
    assert.ok(names.includes('my_bookings'));
    const mine = result(await rpc(browser, profile, 'tools/call',
      { name: 'my_bookings', arguments: { business } }, tokens.access_token));
    assert.ok(!mine.isError, JSON.stringify(mine));
    assert.deepEqual(mine.structuredContent.bookings, []);
  } else {
    t.diagnostic('desk not found: set ACT_DESK_REPO to include a desk read');
  }

  // 7. Refresh.
  const refreshed = await tokenRequest({ grant_type: 'refresh_token', refresh_token: tokens.refresh_token });
  assert.equal(refreshed.status, 200, refreshed.html);
  const renewed = refreshed.json();
  if (profile.sameRefreshToken) {
    assert.equal(renewed.refresh_token, tokens.refresh_token, 'the same refresh token comes back');
  }
  assert.equal(result(await account(renewed.access_token)).structuredContent.customer_id, customer.id);

  // 8. The customer's access is withdrawn: the token is refused with a challenge, and refresh fails.
  const withdrawn = await browser.postJson('/admin/revoke', { customer_id: customer.id }, { authorization: 'Bearer ' + secret });
  assert.equal(withdrawn.status, 200);
  const refused = await account(renewed.access_token);
  assert.equal(refused.status, 401);
  assert.match(refused.headers['www-authenticate'] as string, /error="invalid_token"/);
  assert.equal(challengeUrl(refused.headers['www-authenticate'] as string), origin + '/.well-known/oauth-protected-resource/mcp');
  const again = await tokenRequest({ grant_type: 'refresh_token', refresh_token: renewed.refresh_token ?? tokens.refresh_token });
  assert.equal(again.status, 400);
  assert.equal(again.json().error, 'invalid_grant');
  return { clientId };
}

const slow = { timeout: 120_000 };

// What each endpoint the metadata may advertise answers to a bare request with its own method: proof that it is
// routed and handled, not only that it is not a 404. An endpoint with no entry here fails the test.
type Reply = Awaited<ReturnType<Browser['request']>>;
const oauthError = (reply: Reply) => reply.status === 400 && /^application\/json/.test(reply.headers['content-type'] ?? '')
  && typeof reply.json().error === 'string';
const endpointProbes: Record<string, { method: 'GET' | 'POST'; answers: string; ok: (reply: Reply) => boolean }> = {
  authorization_endpoint: { method: 'GET', answers: '400 error page (no client_id)',
    ok: (reply) => reply.status === 400 && /^text\/html/.test(reply.headers['content-type'] ?? '') },
  token_endpoint: { method: 'POST', answers: '400 OAuth error JSON (RFC 6749 §5.2)', ok: oauthError },
  revocation_endpoint: { method: 'POST', answers: '400 OAuth error JSON (RFC 7009 §2.2.1)', ok: oauthError },
  registration_endpoint: { method: 'POST', answers: '400 registration error JSON (RFC 7591 §3.2.2)', ok: oauthError },
  jwks_uri: { method: 'GET', answers: '200 JWK set with keys',
    ok: (reply) => reply.status === 200 && Array.isArray(reply.json().keys) && reply.json().keys.length > 0 },
};
// RFC 8414 §2 requires these for a code-grant server; OpenID Connect Discovery §3 adds three for its path.
const requiredFields = ['issuer', 'authorization_endpoint', 'token_endpoint', 'response_types_supported'];
const openidRequiredFields = ['jwks_uri', 'subject_types_supported', 'id_token_signing_alg_values_supported'];

test('both discovery documents give the required fields, no openid, no unserved endpoints, and every endpoint answers', slow, async (t) => {
  const { tls, origin } = await bench(t);
  const browser = new Browser(origin, tls.ca);
  const problems: string[] = [];
  for (const [path, required] of [['/.well-known/oauth-authorization-server', requiredFields],
    ['/.well-known/openid-configuration', [...requiredFields, ...openidRequiredFields]]] as const) {
    const reply = await browser.request(path);
    assert.equal(reply.status, 200, path);
    const as = reply.json();
    for (const field of required) {
      if (as[field] === undefined) problems.push(`${path}: required field ${field} missing`);
    }
    if (as.issuer !== origin) problems.push(`${path}: issuer ${as.issuer}, want ${origin}`);
    if (!as.response_types_supported?.includes('code')) problems.push(`${path}: response type code not advertised`);
    if (!as.code_challenge_methods_supported?.includes('S256')) problems.push(`${path}: S256 not advertised`);
    if (!as.token_endpoint_auth_methods_supported?.includes('none')) problems.push(`${path}: public clients (none) not advertised`);
    if (!Array.isArray(as.scopes_supported) || !as.scopes_supported.includes('account')) {
      problems.push(`${path}: scopes_supported lacks account`);
    }
    // The front door issues no ID tokens and routes neither logout nor pushed authorization requests.
    if (as.scopes_supported?.includes('openid')) problems.push(`${path}: openid is in scopes_supported`);
    for (const field of ['end_session_endpoint', 'pushed_authorization_request_endpoint']) {
      if (field in as) problems.push(`${path}: ${field} advertised`);
    }
    const endpoints = Object.keys(as).filter((key) => key.endsWith('_endpoint') || key === 'jwks_uri');
    if (endpoints.length === 0) problems.push(`${path}: advertises no endpoints`);
    for (const field of endpoints) {
      const probe = endpointProbes[field];
      if (!probe) {
        problems.push(`${path}: ${field} advertised, but this test has no expected answer for it`);
        continue;
      }
      const target = new URL(as[field]);
      if (target.origin !== origin) {
        problems.push(`${path}: ${field} is not on the front door: ${as[field]}`);
        continue;
      }
      const served = field === 'registration_endpoint' ? await browser.postJson(target.pathname, {})
        : await browser.request(target.pathname, probe.method, probe.method === 'POST' ? {} : undefined);
      let ok = false;
      try { ok = probe.ok(served); } catch { ok = false; }
      if (!ok) {
        problems.push(`${path}: ${field} ${probe.method} answered ${served.status} ${served.headers['content-type'] ?? ''}`
          + `, want ${probe.answers}`);
      }
    }
  }
  assert.deepEqual(problems, []);
});

test('ChatGPT with its client metadata document connects, reads, refreshes and is refused after withdrawal', slow, async (t) => {
  const setup = await bench(t);
  await connect(t, setup, { ...chatgpt, registration: 'cimd' });
  assert.ok(setup.documents.fetched.includes('/oauth/client.json'), 'the front door read the client document');
});

test('ChatGPT with dynamic registration connects, reads, refreshes and is refused after withdrawal', slow, async (t) => {
  await connect(t, await bench(t), { ...chatgpt, registration: 'dcr' });
});

test('ChatGPT signed out: tools/list works and a protected tool returns the tool-level sign-in challenge', slow, async (t) => {
  const { tls, origin } = await bench(t, { CHATGPT_RESULT_CHALLENGE: '1' });
  const browser = new Browser(origin, tls.ca);
  const profile = { ...chatgpt, registration: 'dcr' } as Profile;
  const tools = result(await rpc(browser, profile, 'tools/list', {})).tools;
  const account = tools.find((tool: { name: string }) => tool.name === 'get_my_account');
  assert.deepEqual(account._meta.securitySchemes, [{ type: 'oauth2', scopes: ['account'] }]);
  const call = result(await rpc(browser, profile, 'tools/call', { name: 'get_my_account', arguments: {} }));
  assert.equal(call.isError, true);
  const [challenge] = call._meta['mcp/www_authenticate'];
  assert.match(challenge, /error="invalid_token"/);
  assert.match(challenge, /error_description="/);
  assert.equal(challengeUrl(challenge), origin + '/.well-known/oauth-protected-resource/mcp');
});

test('Gemini with dynamic registration and a Google redirect connects, keeps its refresh token, and is refused after withdrawal', slow, async (t) => {
  await connect(t, await bench(t), gemini);
});

test('a baseline MCP client (the Muse profile) discovers sign-in from a 401 and connects', slow, async (t) => {
  await connect(t, await bench(t), muse);
});

test('a client that asks for openid although it is not advertised connects', {
  ...slow, todo: 'known gap: the front door issues no ID tokens, so Approve never grants openid and the client returns to sign-in',
}, async (t) => {
  await connect(t, await bench(t), { ...muse, scope: 'account openid' });
});

test('a client that sends resource only at the token endpoint connects', {
  ...slow, todo: 'owner decision: the front door requires resource on the authorization request, not only at the token endpoint',
}, async (t) => {
  await connect(t, await bench(t), { ...muse, resourceOnAuthorize: false });
});
