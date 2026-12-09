// The front door against the real booking desk (desk 0.6, guest mode, on its Shopmonkey fake).
// The desk lives in another repository: set ACT_DESK_REPO to its checkout to run this test.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { createHmac, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';
import { Browser, approve, begin, loopbackPort, opaque, signin, tlsDirectory } from './signin.test.ts';

const deskRepo = process.env.ACT_DESK_REPO;
const business = 'tires';
const businessName = 'Test Tires';
const zone = 'America/Chicago';
const notAct = /\bACT\b|actdesk|Agent Commerce|Agents Welcomed/;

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

// The first stdout line matching `pattern`, or a failure with the process's error output (no secrets are printed).
async function announced(child: ReturnType<typeof python>, pattern: RegExp) {
  let errors = '';
  child.stderr.setEncoding('utf8').on('data', (chunk) => { errors += chunk; });
  const lines = createInterface({ input: child.stdout });
  const timer = setTimeout(() => child.kill(), 15_000);
  try {
    for await (const line of lines) {
      const match = pattern.exec(line);
      if (match) return match[1];
    }
  } finally {
    clearTimeout(timer);
  }
  assert.fail(`process stopped before announcing itself: ${errors.slice(-500)}`);
}

function day(offset: number) {
  return new Date(Date.now() + offset * 86_400_000).toLocaleDateString('en-CA', { timeZone: zone });
}

test('the front door books through the real desk for an OAuth-signed-in customer',
  { skip: deskRepo ? false : 'set ACT_DESK_REPO to a clone of the desk repository with desk 0.6', timeout: 120_000 },
  async (t) => {
    const work = mkdtempSync(join(tmpdir(), 'aw-desk-e2e-'));
    t.after(() => rmSync(work, { recursive: true, force: true }));
    const fakeToken = randomBytes(24).toString('base64url');
    const doorSecret = randomBytes(32).toString('base64url');
    const env = { E2E_SHOPMONKEY_TOKEN: fakeToken, E2E_FRONT_DOOR_SECRET: doorSecret };

    // The booking system: the desk's own loopback Shopmonkey fake.
    const fake = python(t, work, env, '-m', 'actdesk.testing.shopmonkey_fake', '--token-env', 'E2E_SHOPMONKEY_TOKEN');
    const fakeUrl = await announced(fake, /(http:\/\/127\.0\.0\.1:\d+)/);
    const canned = await fetch(fakeUrl + '/v3/canned_service', { headers: { authorization: `Bearer ${fakeToken}` } });
    const services = ((await canned.json()) as { data: { id: string; bookable?: boolean; name: string }[] }).data
      .filter((row) => row.bookable !== false && row.name !== 'Internal shop task');
    const service = services[0].id;

    // The real desk in guest mode, checking the front door's signed assertions with the secret from an environment variable.
    const stateDir = join(work, 'state');
    const week = Object.fromEntries(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map((d) => [d, ['08:00', '17:00']]));
    writeFileSync(join(work, 'desk.json'), JSON.stringify({
      business_name: businessName, zone, services_wording: {}, staff_names: {},
      rules_text: "Give us a day's notice.", payment_text: 'Pay at the shop.', notice_minutes: 60,
      identity: { kind: 'guest', front_door_secret_env: 'E2E_FRONT_DOOR_SECRET', front_door_business: business },
      customers: 'create',
      smtp: null, approval_routes: ['relayed_yes'], request_id_meta_key: null, state_dir: stateDir,
      listen: { host: '127.0.0.1', port: await loopbackPort() }, extensions: null,
      adapter: { module: 'actdesk.adapters.shopmonkey:Shopmonkey', settings: {
        token_env: 'E2E_SHOPMONKEY_TOKEN', base_url: fakeUrl, zone, bays: 1, hours: week, slot_minutes: 30,
        service_minutes: { [service]: 60 }, lock_file: join(work, 'write.lock') } },
    }), { mode: 0o600 });
    const desk = python(t, work, env, '-m', 'actdesk', '--settings', join(work, 'desk.json'));
    const deskUrl = await announced(desk, /Desk listening on (http:\/\/127\.0\.0\.1:\d+)\/mcp/);

    // The front door, over TLS, with DESKS mapping one business to that desk.
    const tls = tlsDirectory(t);
    const stub = await startStubBusiness({ secret });
    t.after(stub.close);
    const origin = 'https://127.0.0.1:' + await loopbackPort();
    const doorData = join(tls.dir, 'store');
    const desks = join(work, 'desks.json');
    writeFileSync(desks, JSON.stringify({ [business]: { name: businessName, url: deskUrl, secret_env: 'TIRES_DESK_SECRET' } }));
    const door = await startFrontDoor(loadConfig({
      ...ok, PUBLIC_URL: origin, BRIDGE_URL: stub.url, TLS_CERT_FILE: tls.cert, TLS_KEY_FILE: tls.key,
      DATA_DIR: doorData, BENCH_TOKEN: opaque(), DESKS: desks, TIRES_DESK_SECRET: doorSecret,
    }));
    t.after(door.close);
    const browser = new Browser(origin, tls.ca);

    // Two customers sign in through OAuth, each in their own browser.
    const registered = await browser.postJson('/reg', {
      client_name: 'Desk e2e app', redirect_uris: ['http://127.0.0.1:41001/callback'], token_endpoint_auth_method: 'none',
      grant_types: ['authorization_code', 'refresh_token'], response_types: ['code'],
    });
    assert.equal(registered.status, 201);
    const client = registered.json().client_id as string;
    const [a, b] = stub.customers;
    const signedIn = async (customer: typeof a) => {
      const jar = new Browser(origin, tls.ca);
      const flow = begin(jar, origin, client);
      return (await approve(jar, await signin(jar, await flow.page(), customer), flow, origin)).access_token;
    };
    const tokenA = await signedIn(a);
    const tokenB = await signedIn(b);

    // Every result names the business and never ACT.
    async function tool(name: string, args: Record<string, unknown>, token?: string) {
      const reply = await browser.postJson('/mcp', {
        jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: { business, ...args } },
      }, {
        accept: 'application/json, text/event-stream', 'mcp-protocol-version': '2025-11-25',
        ...(token ? { authorization: 'Bearer ' + token } : {}),
      });
      assert.equal(reply.status, 200, `${name}: HTTP ${reply.status}`);
      const data = reply.headers['content-type']?.includes('text/event-stream')
        ? reply.html.split(/\r?\n/).find((line) => line.startsWith('data:'))!.slice(5) : reply.html;
      const result = JSON.parse(data).result;
      assert.ok(result && !result.isError, `${name}: the call failed`);
      assert.doesNotMatch(reply.html, notAct, `${name} names ACT`);
      assert.equal(result.structuredContent.business, businessName, `${name} names the business`);
      return result.structuredContent;
    }

    // Signed out: offerings and availability.
    const offerings = await tool('offerings', {});
    assert.equal(offerings.business_name, businessName);
    assert.ok(offerings.services.some((row: { id: string }) => row.id === service));
    const slots = (await tool('availability', { service, day_from: day(3), day_to: day(3) })).slots;
    assert.ok(slots.length > 0, 'the desk offers open times');

    // A signed-in guest quotes with contact details, confirms, then sees the booking.
    const quote = await tool('quote', {
      kind: 'book', service, start: slots[0].start, name: 'Guest E2E', phone: '+15550180001', email: 'guest-e2e@example.test',
    }, tokenA);
    assert.ok(quote.approval_id, 'the quote carries an approval ID');
    const booked = await tool('confirm', { approval_id: quote.approval_id, answer: 'yes', approved_by: 'person' }, tokenA);
    assert.equal(booked.status, 'booked');
    const mine = (await tool('my_bookings', {}, tokenA)).bookings.map((row: { reference: string }) => row.reference);
    assert.deepEqual(mine, [booked.reference]);

    // A second signed-in customer quotes too, so their own reference reaches the desk,
    // and still cannot see the first customer's booking.
    const open = (await tool('availability', { service, day_from: day(3), day_to: day(3) })).slots;
    assert.ok(open.length > 0, 'the desk still offers open times');
    const quoteB = await tool('quote', {
      kind: 'book', service, start: open[0].start, name: 'Guest E2E Two', phone: '+15550180002', email: 'guest-e2e-2@example.test',
    }, tokenB);
    assert.ok(quoteB.approval_id, `the second customer gets a quote: ${quoteB.status} ${quoteB.reason}`);
    assert.deepEqual(await tool('my_bookings', {}, tokenB), { business: businessName, bookings: [] });
    const other = await tool('status', { reference: booked.reference }, tokenB);
    assert.deepEqual([other.status, other.reason], ['refused', 'not_yours']);
    assert.ok(!JSON.stringify(other).includes(slots[0].start), 'the refusal shows nothing of the booking');

    // The desk saw the pairwise reference, never the raw OAuth subject: counts of matching journal rows only.
    const guestKey = readFileSync(join(stateDir, 'guest.key'));
    const doorKey = readFileSync(join(doorData, 'desk-ref.key'));
    const pairwise = (subject: string) => createHmac('sha256', doorKey).update(`ref/v1\0${business}\0${subject}`).digest('base64url');
    const stored = (value: string) => 'front_door:' + createHmac('sha256', guestKey).update(value).digest('hex');
    const count = spawnSync('python3', ['-B', '-c', [
      'import json, sqlite3, sys',
      'db = sqlite3.connect(sys.argv[1])',
      'print(json.dumps([db.execute("SELECT COUNT(*) FROM guests WHERE ref = ?", (r,)).fetchone()[0] for r in sys.argv[2:]]))',
    ].join('\n'), join(stateDir, 'desk.sqlite3'), stored(pairwise(a.id)), stored(a.id), stored(pairwise(b.id)), stored(b.id)],
    { encoding: 'utf8' });
    assert.equal(count.status, 0, count.stderr);
    assert.deepEqual(JSON.parse(count.stdout), [1, 0, 1, 0], 'bindings: pairwise A, raw A, pairwise B, raw B');

    const funnel = spawnSync('python3', ['-B', '-m', 'actdesk.funnel', '--state-dir', stateDir],
      { cwd: work, env: { ...process.env, PYTHONPATH: deskRepo }, encoding: 'utf8' });
    assert.equal(funnel.status, 0, funnel.stderr);
    const counts = JSON.parse(funnel.stdout);
    assert.deepEqual([counts.front_door.quoted, counts.front_door.approved, counts.front_door.booked], [2, 1, 1]);
    assert.equal(counts.poppy.quoted + counts.token.quoted, 0, 'every write came through the front door');
  });
