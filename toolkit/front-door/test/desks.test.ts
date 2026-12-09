import assert from 'node:assert/strict';
import { createHmac, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { BridgeClient } from '../src/bridge.ts';
import { ConfigError, loadBridgeSpec, loadConfig } from '../src/config.ts';
import { doorAssertion } from '../src/desks.ts';
import { createMcp } from '../src/mcp.ts';
import type { TokenLookup } from '../src/mcp.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret, specPath, temporaryJson } from './helpers.ts';

const revision = '2025-11-25';
const spec = loadBridgeSpec(specPath);
const notAct = /\bACT\b|actdesk|Agent Commerce|Agents Welcomed/;
const deskTools = ['offerings', 'availability', 'quote', 'confirm', 'my_bookings', 'status', 'claim_start', 'claim_finish'];
const signedOut = ['offerings', 'availability'];
const start = '2027-02-10T10:00:00-06:00';
const args: Record<string, Record<string, string>> = {
  offerings: {},
  availability: { service: '1', day_from: '2027-02-10', day_to: '2027-02-10' },
  quote: { service: '1', start },
  confirm: { approval_id: 'Q1', answer: 'yes' },
  my_bookings: {},
  status: { reference: '5' },
  claim_start: { phone: '+15550100' },
  claim_finish: { phone: '+15550100', code: '123456' },
};

// Result shapes follow the desk README's tool table and the 0.6 spec's C1.
function deskPayload(tool: string, businessName: string): Record<string, unknown> {
  switch (tool) {
    case 'offerings': return { business_name: businessName, rules_text: '24 hours’ notice.', payment_text: 'Pay at the visit.',
      services: [{ id: '1', name: 'Consult', minutes: 30, price_cents: 9500, currency: 'USD', staff: ['2'] }] };
    case 'availability': return { slots: [{ service: '1', staff: '2', start, staff_name: 'Alex' }] };
    case 'quote': return { terms: { kind: 'book', service_name: 'Consult', start, total_cents: 9500, currency: 'USD' },
      fingerprint: 'f1', approval_id: 'Q1', ask: 'Book Consult on Wednesday? $95.00. Please say yes to confirm.' };
    case 'confirm': return { status: 'booked', reference: '5', booking_id: '5', references: ['5'], summary: 'Booked Consult.',
      message: 'Booked Consult. The total is $95.00. Your booking ID 5.' };
    case 'my_bookings': return { bookings: [] };
    case 'status': return { status: 'booked', reference: '5', booking_id: '5', message: 'Your booking ID 5.' };
    case 'claim_start': return { status: 'code_sent', message: 'We sent a 6-digit code.' };
    default: return { status: 'linked', message: 'Your bookings are linked.' };
  }
}

type Door = { v: number; aud: string; ref?: string; iat: number; exp: number; jti: string };
type Seen = { authorization: string | undefined; customerRef: string | undefined; assertion: string | undefined;
  door: Door | undefined; body: Record<string, any> };

// The vector the desk's tests also check (actdesk/tests/test_door.py), so both sides sign the same bytes.
const vector = {
  secret: 'fixed-vector-desk-secret-0123456789', business: 'fern', ref: 'KG-UhAYNjWrK9cLXSmKJVLHQbO4xnusJV-yWdTqKfo8', // gitleaks:allow (a test vector)
  now: 1767225600_000, jti: 'AAECAwQFBgcICQoLDA0ODw',
  payload: '{"v":1,"aud":"fern","ref":"KG-UhAYNjWrK9cLXSmKJVLHQbO4xnusJV-yWdTqKfo8","iat":1767225600,"exp":1767225660,"jti":"AAECAwQFBgcICQoLDA0ODw"}',
  header: 'eyJ2IjoxLCJhdWQiOiJmZXJuIiwicmVmIjoiS0ctVWhBWU5qV3JLOWNMWFNtS0pWTEhRYk80eG51c0pWLXlXZFRxS2ZvOCIsImlhdCI6' +
    'MTc2NzIyNTYwMCwiZXhwIjoxNzY3MjI1NjYwLCJqdGkiOiJBQUVDQXdRRkJnY0lDUW9MREEwT0R3In0' +
    '.A8K3mJxbz4Prm8H7f1YXD1v5voMOZ080WT8IeJ86ME8',
};

// What a desk does with ACT-Door-Assertion: check the signature over the payload part as sent, then read it.
function verified(header: string | undefined, deskSecret: string): Door | undefined {
  const [payload, signature, ...rest] = (header ?? '').split('.');
  if (!payload || rest.length) return undefined;
  const expected = createHmac('sha256', deskSecret).update(`act-door/v1\0${payload}`).digest('base64url');
  return signature === expected ? JSON.parse(Buffer.from(payload, 'base64url').toString('utf8')) : undefined;
}

async function fakeDesk(t: TestContext, businessName: string) {
  const deskSecret = randomBytes(32).toString('hex');
  const seen: Seen[] = [];
  let mode: 'ok' | 'rpc_error' | 'http_500' | 'huge' | 'large' = 'ok';
  const server = createServer(async (request, response) => {
    let text = '';
    for await (const chunk of request) text += chunk;
    const body = JSON.parse(text);
    const assertion = request.headers['act-door-assertion'] as string | undefined;
    const door = verified(assertion, deskSecret);
    seen.push({ authorization: request.headers.authorization, customerRef: request.headers['act-customer-ref'] as string | undefined,
      assertion, door, body });
    const send = (status: number, value: unknown) =>
      response.writeHead(status, { 'content-type': 'application/json' }).end(JSON.stringify(value));
    if (request.url !== '/mcp' || request.method !== 'POST') return send(404, {});
    if (door === undefined) return send(401, {});
    if (mode === 'http_500') return send(500, {});
    if (mode === 'rpc_error') return send(200, { jsonrpc: '2.0', id: body.id, error: { code: -32602, message: 'Invalid tool name or arguments' } });
    if (mode === 'huge' || mode === 'large') {
      const filler = 'x'.repeat(mode === 'huge' ? 1_100_000 : 900_000);
      return send(200, { jsonrpc: '2.0', id: body.id, result: { structuredContent: { services: [], filler } } });
    }
    const name = body.params.name;
    const payload = !door.ref && !signedOut.includes(name)
      ? { status: 'refused', reason: 'customer_ref_required' } : deskPayload(name, businessName);
    send(200, { jsonrpc: '2.0', id: body.id, result: { structuredContent: payload, content: [{ type: 'text', text: JSON.stringify(payload) }] } });
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const address = server.address();
  if (address === null || typeof address === 'string') throw new Error('Fake desk has no TCP address');
  const close = () => new Promise<void>((resolve) => server.close(() => resolve()));
  t.after(close);
  return { url: `http://127.0.0.1:${address.port}`, secret: deskSecret, seen, close, fail: (next: typeof mode) => { mode = next; } };
}

function temporaryDir(t: TestContext) {
  const directory = mkdtempSync(join(tmpdir(), 'aw-front-door-data-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  return directory;
}

// The reference the desk should see: base64url(HMAC-SHA256(K, "ref/v1\0" + business + "\0" + subject)), K in DATA_DIR.
function pairwise(dataDir: string, business: string, subject: string) {
  const key = readFileSync(join(dataDir, 'desk-ref.key'));
  return createHmac('sha256', key).update(`ref/v1\0${business}\0${subject}`).digest('base64url');
}

async function fixture(t: TestContext, dataDir = temporaryDir(t)) {
  const fern = await fakeDesk(t, 'Fern Studio');
  const oak = await fakeDesk(t, 'Oak Garage');
  const desks = temporaryJson(t, 'desks.json', {
    fern: { name: 'Fern Studio', url: fern.url, secret_env: 'FERN_DESK_SECRET' },
    oak: { name: 'Oak Garage', url: oak.url, secret_env: 'OAK_DESK_SECRET' },
  });
  const config = loadConfig({ ...ok, DATA_DIR: dataDir, DESKS: desks, FERN_DESK_SECRET: fern.secret, OAK_DESK_SECRET: oak.secret });
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const subjects = new Map<string, string>();
  const signIn = (customerId: string) => {
    const bearer = randomBytes(32).toString('hex');
    subjects.set(bearer, customerId);
    return bearer;
  };
  const token = signIn('customer-a');
  const lookup: TokenLookup = async (bearer) => subjects.has(bearer)
    ? { customerId: subjects.get(bearer)!, clientId: 'bench-client', redirectHost: 'example.test' } : null;
  const handle = createMcp({ config, spec, bridge: new BridgeClient(stub.url, secret), lookup });
  const ref = (business: string, subject = 'customer-a') => pairwise(dataDir, business, subject);

  async function rpc(method: string, params: Record<string, unknown>, bearer?: string) {
    const headers = new Headers({
      'content-type': 'application/json', accept: 'application/json, text/event-stream', 'mcp-protocol-version': revision,
    });
    if (bearer) headers.set('authorization', `Bearer ${bearer}`);
    const res = await handle(new Request(config.resource, {
      method: 'POST', headers, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
    }), { ip: '127.0.0.1' });
    const text = await res.text();
    const data = res.headers.get('content-type')?.includes('text/event-stream')
      ? text.split(/\r?\n/).find((line) => line.startsWith('data:'))?.slice(5) : text;
    return { res, text, body: data ? JSON.parse(data) : undefined };
  }
  const call = (name: string, business: unknown, bearer?: string, extra: Record<string, unknown> = {}) =>
    rpc('tools/call', { name, arguments: { ...args[name], ...extra, ...(business === undefined ? {} : { business }) } }, bearer);
  return { fern, oak, token, rpc, call, signIn, ref, dataDir };
}

test('tools/list adds the eight desk tools, each choosing a business from the map', async (t) => {
  const { rpc, token } = await fixture(t);
  for (const bearer of [undefined, token]) {
    const { body, text } = await rpc('tools/list', {}, bearer);
    const tools = body.result.tools as { name: string; inputSchema: any; securitySchemes: unknown[]; description: string }[];
    const names = tools.map((tool) => tool.name);
    for (const name of deskTools) {
      assert.ok(names.includes(name), name);
      const tool = tools.find((entry) => entry.name === name)!;
      assert.deepEqual(tool.inputSchema.properties.business.enum, ['fern', 'oak']);
      assert.ok(tool.inputSchema.required.includes('business'));
      assert.match(tool.description, /Fern Studio/);
      assert.equal(tool.securitySchemes.some((scheme: any) => scheme.type === 'noauth'), signedOut.includes(name));
    }
    assert.doesNotMatch(text, notAct);
  }
});

test('a signed-in call reaches the mapped desk with a signed assertion of a pairwise customer reference', async (t) => {
  const { fern, oak, token, call, ref } = await fixture(t);
  for (const name of deskTools) {
    const { res, body, text } = await call(name, 'fern', token);
    assert.equal(res.status, 200, name);
    const seen = fern.seen.at(-1)!;
    // The secret never travels, and neither does a bare reference header.
    assert.deepEqual([seen.authorization, seen.customerRef], [undefined, undefined], name);
    assert.equal(seen.door?.aud, 'fern', name);
    // Offerings and availability need no customer, so a signed-in call sends no reference either.
    assert.equal(seen.door.ref, signedOut.includes(name) ? undefined : ref('fern'), name);
    assert.equal(seen.body.method, 'tools/call');
    assert.equal(seen.body.params.name, name);
    assert.deepEqual(seen.body.params.arguments, args[name]);
    assert.notEqual(body.result.isError, true, name);
    assert.deepEqual(body.result.structuredContent, { ...deskPayload(name, 'Fern Studio'), business: 'Fern Studio' });
    assert.deepEqual(JSON.parse(body.result.content[0].text), body.result.structuredContent);
    assert.doesNotMatch(text, notAct);
  }
  assert.equal(fern.seen.length, deskTools.length);
  assert.equal(oak.seen.length, 0);
  const { body } = await call('offerings', 'oak', token);
  assert.equal(body.result.structuredContent.business, 'Oak Garage');
  assert.equal(oak.seen.at(-1)!.door?.aud, 'oak');
  assert.equal(verified(oak.seen.at(-1)!.assertion, fern.secret), undefined, 'each desk has its own secret');
  assert.equal(fern.seen.length, deskTools.length);
  await call('my_bookings', 'oak', token);
  assert.equal(oak.seen.at(-1)!.door?.ref, ref('oak'));
  assert.notEqual(ref('oak'), ref('fern'));
});

test('the customer reference is a keyed hash per business that passes the desk reference check', async (t) => {
  const dataDir = temporaryDir(t);
  const { fern, oak, signIn, call, ref } = await fixture(t, dataDir);
  const key = statSync(join(dataDir, 'desk-ref.key'));
  assert.equal(key.size, 32);
  assert.equal(key.mode & 0o777, 0o600);
  const seen = new Set<string>();
  for (const subject of ['customer-a', 'a b', 'x'.repeat(300), 'josé', '日本', 'cust\r\nACT-Customer-Ref: victim', 'ann@example.test']) {
    const bearer = signIn(subject);
    for (const [business, desk] of [['fern', fern], ['oak', oak]] as const) {
      const { body, text } = await call('my_bookings', business, bearer);
      assert.notEqual(body.result.isError, true, subject);
      const sent = desk.seen.at(-1)!.door!.ref!;
      assert.match(sent, /^[A-Za-z0-9_-]{22,256}$/, subject);
      assert.equal(sent, ref(business, subject));
      assert.ok(!sent.includes(subject) && !text.includes(sent), subject);
      seen.add(sent);
    }
  }
  assert.equal(seen.size, 14);
  // The same key and IDs give the same reference after a restart; another key gives another.
  const again = await fixture(t, dataDir);
  await again.call('my_bookings', 'fern', again.token);
  assert.equal(again.fern.seen.at(-1)!.door?.ref, ref('fern'));
  const other = await fixture(t);
  await other.call('my_bookings', 'fern', other.token);
  assert.notEqual(other.fern.seen.at(-1)!.door?.ref, ref('fern'));
});

test('each assertion has exactly the contract keys, a 60-second life and a fresh jti', async (t) => {
  const { fern, token, call } = await fixture(t);
  const before = Math.floor(Date.now() / 1000);
  await call('my_bookings', 'fern', token);
  await call('my_bookings', 'fern', token);
  await call('offerings', 'fern', token);
  const after = Math.floor(Date.now() / 1000);
  const doors = fern.seen.map((seen) => seen.door!);
  for (const [index, seen] of fern.seen.entries()) {
    assert.match(seen.assertion!, /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}$/, 'unpadded base64url payload and signature');
    const door = doors[index];
    assert.deepEqual(Object.keys(door), index < 2 ? ['v', 'aud', 'ref', 'iat', 'exp', 'jti'] : ['v', 'aud', 'iat', 'exp', 'jti']);
    assert.equal(door.v, 1);
    assert.ok(Number.isInteger(door.iat) && door.iat >= before && door.iat <= after);
    assert.equal(door.exp, door.iat + 60);
    assert.match(door.jti, /^[A-Za-z0-9_-]{22,}$/);
  }
  assert.equal(new Set(doors.map((door) => door.jti)).size, 3, 'every call gets its own jti');
});

test('the signature matches the vector the desk also checks', () => {
  const header = doorAssertion(vector.secret, vector.business, vector.ref, vector.now, vector.jti);
  assert.equal(header, vector.header);
  assert.equal(Buffer.from(header.split('.')[0], 'base64url').toString('utf8'), vector.payload);
  assert.deepEqual(verified(header, vector.secret), JSON.parse(vector.payload));
});

test('a damaged reference key stops startup', async (t) => {
  const dataDir = temporaryDir(t);
  writeFileSync(join(dataDir, 'desk-ref.key'), randomBytes(16), { mode: 0o600 });
  await assert.rejects(fixture(t, dataDir), /desk-ref\.key/);
});

test('an unknown business is refused without contacting any desk', async (t) => {
  const { fern, oak, token, call } = await fixture(t);
  for (const business of ['elm', undefined, 7, 'toString', '__proto__', 'hasOwnProperty', ['fern'], 'FERN', 'fern ']) {
    const { res, body, text } = await call('quote', business, token);
    assert.equal(res.status, 200);
    assert.equal(body.result.isError, true);
    assert.equal(body.result.structuredContent.reason, 'unknown_business');
    assert.match(body.result.content[0].text, /Fern Studio.*Oak Garage/);
    assert.doesNotMatch(text, notAct);
  }
  assert.equal(fern.seen.length + oak.seen.length, 0);
});

test('signed-out offerings and availability forward without a customer reference; other desk tools need sign-in', async (t) => {
  const { fern, call } = await fixture(t);
  for (const name of signedOut) {
    const { res, body } = await call(name, 'fern');
    assert.equal(res.status, 200);
    assert.equal(body.result.structuredContent.business, 'Fern Studio');
    assert.deepEqual([fern.seen.at(-1)!.authorization, fern.seen.at(-1)!.customerRef], [undefined, undefined]);
    assert.ok(fern.seen.at(-1)!.door, 'a signed-out call still carries an assertion');
    assert.ok(!('ref' in fern.seen.at(-1)!.door!), 'with no ref');
  }
  for (const name of deskTools.filter((tool) => !signedOut.includes(tool))) {
    const { res } = await call(name, 'fern');
    assert.equal(res.status, 401, name);
    assert.match(res.headers.get('www-authenticate') ?? '', /resource_metadata=/);
  }
  assert.equal(fern.seen.length, signedOut.length);
});

test('extra arguments cannot choose another customer reference', async (t) => {
  const { fern, token, call, ref } = await fixture(t);
  await call('my_bookings', 'fern', token, { customer_ref: 'customer-b', 'ACT-Customer-Ref': 'customer-b', ref: 'customer-b' });
  assert.equal(fern.seen.at(-1)!.door?.ref, ref('fern'));
});

test('quote lists optional name, phone and email for a new customer', async (t) => {
  const { fern, token, rpc, call } = await fixture(t);
  const { body } = await rpc('tools/list', {});
  const quote = body.result.tools.find((tool: { name: string }) => tool.name === 'quote');
  for (const field of ['name', 'phone', 'email']) {
    assert.equal(quote.inputSchema.properties[field]?.type, 'string', field);
    assert.ok(!quote.inputSchema.required.includes(field), field);
  }
  const contact = { name: 'Ann Lee', phone: '+15550100', email: 'ann@example.test' };
  await call('quote', 'fern', token, contact);
  assert.deepEqual(fern.seen.at(-1)!.body.params.arguments, { ...args.quote, ...contact });
});

test('claim_finish offers the desk’s optional sign_out_others and is marked destructive, as the desk marks it', async (t) => {
  const { fern, token, rpc, call } = await fixture(t);
  const { body } = await rpc('tools/list', {});
  const claim = body.result.tools.find((tool: { name: string }) => tool.name === 'claim_finish');
  assert.equal(claim.inputSchema.properties.sign_out_others?.type, 'boolean');
  assert.ok(!claim.inputSchema.required.includes('sign_out_others'));
  assert.match(claim.description,
    /Set sign_out_others to true to unlink every other assistant or browser from this customer\./);
  assert.equal(claim.annotations.destructiveHint, true);
  await call('claim_finish', 'fern', token, { ...args.claim_finish, sign_out_others: true });
  assert.deepEqual(fern.seen.at(-1)!.body.params.arguments, { ...args.claim_finish, sign_out_others: true });
});

test('a desk secret with unsafe characters is refused at load and never echoed', async (t) => {
  const desks = temporaryJson(t, 'desks.json', { fern: { name: 'Fern Studio', url: 'http://127.0.0.1:8100', secret_env: 'FERN_DESK_SECRET' } });
  for (const bad of ['TOPSECRET\nPART2', 'TOPSECRET PART2', 'TOPSECRET\u00e9', 'TOPSECRET\r\n']) {
    assert.throws(() => loadConfig({ ...ok, DESKS: desks, FERN_DESK_SECRET: bad }),
      (error) => error instanceof ConfigError && /^DESKS/.test(error.message) && !/TOPSECRET|PART2/.test(error.message), JSON.stringify(bad));
  }
  // A secret that skipped the load check still never reaches the client.
  const fern = await fakeDesk(t, 'Fern Studio');
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const config = { ...loadConfig({ ...ok, DATA_DIR: temporaryDir(t) }),
    desks: new Map([['fern', { name: 'Fern Studio', url: fern.url, secret: 'TOPSECRET\nPART2' }]]) };
  const handle = createMcp({ config, spec, bridge: new BridgeClient(stub.url, secret), lookup: async () => null });
  const res = await handle(new Request(config.resource, {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream', 'mcp-protocol-version': revision },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'offerings', arguments: { business: 'fern' } } }),
  }), { ip: '127.0.0.1' });
  const text = await res.text();
  assert.match(text, /Fern Studio is temporarily unavailable/);
  assert.doesNotMatch(text, /TOPSECRET|PART2|Bearer|invalid header/);
  // The secret only keys the signature, so the desk refuses the call and nothing of the secret is sent.
  assert.equal(fern.seen.length, 1);
  assert.doesNotMatch(JSON.stringify(fern.seen), /TOPSECRET|PART2/);
});

test('a desk reply over 1 MB is refused; a smaller one passes', async (t) => {
  const { fern, token, call } = await fixture(t);
  fern.fail('huge');
  const huge = await call('offerings', 'fern', token);
  assert.equal(huge.body.result.isError, true);
  assert.match(huge.body.result.content[0].text, /Fern Studio is temporarily unavailable/);
  fern.fail('large');
  const large = await call('offerings', 'fern', token);
  assert.notEqual(large.body.result.isError, true);
  assert.equal(large.body.result.structuredContent.business, 'Fern Studio');
});

test('capabilities no longer claim the connection cannot change records', async (t) => {
  const { call } = await fixture(t);
  const { body } = await call('get_capabilities', undefined);
  assert.ok(!body.result.structuredContent.will_not_do.includes('Change business records'));
  assert.ok(body.result.structuredContent.needs_sign_in.includes('confirm'));
  assert.ok(!body.result.structuredContent.needs_sign_in.includes('offerings'));
});

test('a bridge operation cannot share a desk tool name', async (t) => {
  const { fern } = await fixture(t);
  const desks = new Map([['fern', { name: 'Fern Studio', url: fern.url, secret: fern.secret }]]);
  const clashing = { ...spec, operations: [{ ...spec.operations[0], name: 'status' }] };
  assert.throws(() => createMcp({ config: { ...loadConfig(ok), desks }, spec: clashing,
    bridge: new BridgeClient('http://127.0.0.1:1', secret), lookup: async () => null }), /status/);
});

test('a platform retry key reaches the desk; a progress token does not', async (t) => {
  const { fern, token, rpc } = await fixture(t);
  await rpc('tools/call', { name: 'confirm', arguments: { ...args.confirm, business: 'fern' },
    _meta: { 'example/request-id': 'retry-1', progressToken: 'progress-1' } }, token);
  assert.deepEqual(fern.seen.at(-1)!.body.params._meta, { 'example/request-id': 'retry-1' });
});

test('desk failures name the business and never ACT', async (t) => {
  const { fern, token, call } = await fixture(t);
  for (const mode of ['rpc_error', 'http_500'] as const) {
    fern.fail(mode);
    const { res, body, text } = await call('quote', 'fern', token);
    assert.equal(res.status, 200);
    assert.equal(body.result.isError, true);
    assert.match(body.result.content[0].text, /Fern Studio/);
    assert.doesNotMatch(text, notAct);
    assert.doesNotMatch(text, /127\.0\.0\.1|ECONN|stack/);
  }
  await fern.close();
  const { body, text } = await call('status', 'fern', token);
  assert.equal(body.result.isError, true);
  assert.match(body.result.content[0].text, /Fern Studio/);
  assert.doesNotMatch(text, /127\.0\.0\.1|ECONN|stack/);
});

test('the desk map loads from DESKS and refuses bad entries', (t) => {
  const deskSecret = randomBytes(32).toString('hex');
  const load = (value: unknown, env: Record<string, string> = { FERN_DESK_SECRET: deskSecret }) =>
    loadConfig({ ...ok, ...env, DESKS: temporaryJson(t, 'desks.json', value) });
  const good = { name: 'Fern Studio', url: 'http://127.0.0.1:8100', secret_env: 'FERN_DESK_SECRET' };
  assert.equal(loadConfig(ok).desks, null);
  assert.deepEqual(load({ fern: good }).desks?.get('fern'), { name: 'Fern Studio', url: 'http://127.0.0.1:8100', secret: deskSecret });
  assert.equal(load({ fern: { ...good, url: 'https://desk.example.com' } }).desks?.get('fern')?.url, 'https://desk.example.com');
  for (const bad of [
    {}, [], { fern: good, Fern: good }, { 'fern studio': good },
    { fern: { ...good, url: 'http://desk.example.com' } },
    { fern: { ...good, url: 'http://127.0.0.1:8100/mcp' } },
    { fern: { ...good, name: '' } },
    { fern: { ...good, secret_env: 'MISSING_DESK_SECRET' } },
    { fern: { ...good, extra: true } },
  ]) {
    assert.throws(() => load(bad), (error) => error instanceof ConfigError && /^DESKS/.test(error.message), JSON.stringify(bad));
  }
});

test('the running front door forwards to a configured desk', async (t) => {
  const fern = await fakeDesk(t, 'Fern Studio');
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const desks = temporaryJson(t, 'desks.json', { fern: { name: 'Fern Studio', url: fern.url, secret_env: 'FERN_DESK_SECRET' } });
  const door = await startFrontDoor(loadConfig({ ...ok, DATA_DIR: temporaryDir(t), BRIDGE_URL: stub.url, DESKS: desks,
    FERN_DESK_SECRET: fern.secret }));
  t.after(door.close);
  const res = await fetch(door.url + '/mcp', {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream', 'mcp-protocol-version': revision },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'offerings', arguments: { business: 'fern' } } }),
  });
  const text = await res.text();
  assert.equal(res.status, 200);
  assert.match(text, /Fern Studio/);
  assert.equal(fern.seen.length, 1);
});
