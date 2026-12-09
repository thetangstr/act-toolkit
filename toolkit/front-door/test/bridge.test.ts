import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { BridgeClient, BridgeUnavailable } from '../src/bridge.ts';
import { loadConfig } from '../src/config.ts';
import { logRequest } from '../src/log.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';

async function bridgeReturning(t: TestContext, body: unknown): Promise<BridgeClient> {
  const server = createServer((_request, response) => {
    response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(body));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise<void>((resolve, reject) => {
    server.close((error) => error ? reject(error) : resolve());
  }));
  const address = server.address();
  assert(address && typeof address !== 'string');
  return new BridgeClient(`http://127.0.0.1:${address.port}`, secret);
}

const customer = { customer_id: 'customer-a', display_name: 'Test Customer', email: 'a@example.test' };

test('wrong password is null, not an error', async (t) => {
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const client = new BridgeClient(stub.url, secret);
  const [a] = stub.customers;
  assert.equal(await client.verifyPassword(a.username, 'wrong'), null);
});

test('verifyPassword rejects malformed HTTP 200 bodies', async (t) => {
  for (const body of [{ ...customer, customer_id: '' }, { ...customer, display_name: 1 },
    { ...customer, email: '' }, {}, null]) {
    const client = await bridgeReturning(t, body);
    await assert.rejects(client.verifyPassword(customer.email, 'test password'), BridgeUnavailable,
      JSON.stringify(body));
  }
});

test('resolveCustomer rejects malformed HTTP 200 bodies', async (t) => {
  for (const body of [{ ...customer, created: 'false' }, customer, { created: false }, null]) {
    const client = await bridgeReturning(t, body);
    await assert.rejects(client.resolveCustomer(customer.email), BridgeUnavailable, JSON.stringify(body));
  }
});

test('read rejects malformed HTTP 200 bodies', async (t) => {
  for (const body of [{ text: 'Summary', data: [] }, { text: 'Summary', data: null },
    { text: 'Summary', data: 'record' }, { text: '', data: {} }, null]) {
    const client = await bridgeReturning(t, body);
    await assert.rejects(client.read('/agent-bridge/customers/{customer_id}/account', customer.customer_id),
      BridgeUnavailable, JSON.stringify(body));
  }
});

test('a dead bridge is BridgeUnavailable', async () => {
  const stub = await startStubBusiness({ secret });
  await stub.close();
  const dead = new BridgeClient(stub.url, secret);
  await assert.rejects(dead.verifyPassword('x', 'y'), BridgeUnavailable);
});

test('bridge timeout and 500 are BridgeUnavailable', async (t) => {
  for (const failWith of [500, 'timeout'] as const) {
    const stub = await startStubBusiness({ secret, failWith });
    t.after(stub.close);
    const client = new BridgeClient(stub.url, secret, failWith === 'timeout' ? 100 : 5000);
    await assert.rejects(client.version(), BridgeUnavailable);
  }
});

test('startup_fails_when_bridge_lacks_a_call', async (t) => {
  const stub = await startStubBusiness({ secret, omitCalls: ['account'] });
  t.after(stub.close);
  await assert.rejects(startFrontDoor(loadConfig({ ...ok, BRIDGE_URL: stub.url })), /account/);
});

test('startup requires further reads by their route names', async (t) => {
  const stub = await startStubBusiness({ secret, omitCalls: ['bookings'] });
  t.after(stub.close);
  await assert.rejects(startFrontDoor(loadConfig({ ...ok, BRIDGE_URL: stub.url })), /bookings/);
});

test('front door serves health after validating the bridge', async (t) => {
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const frontDoor = await startFrontDoor(loadConfig({ ...ok, BRIDGE_URL: stub.url }));
  t.after(frontDoor.close);
  assert.equal(new URL(frontDoor.url).hostname, '127.0.0.1');
  assert.equal((await fetch(new URL('/healthz', frontDoor.url))).status, 200);
  assert.equal((await fetch(new URL('/mcp', frontDoor.url))).status, 404);
});

test('log refuses unknown keys', () => {
  const fields = {
    time: '2026-11-23T00:00:00Z', method: 'GET', operation: null, outcome: 'ok',
    revision: null, origin_present: false, ua_family: 'other', client_id: null,
    redirect_host: null, customer_hash: null,
  };
  assert.throws(() => logRequest({ ...fields, token: 'x' } as never));
});
