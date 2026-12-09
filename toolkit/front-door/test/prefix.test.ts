import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { test } from 'node:test';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { fixture, ok, secret } from './helpers.ts';
import { opaque, tlsDirectory } from './signin.test.ts';

const continuation = 'http://127.0.0.1:41941/callback';

test('unsigned and registration quotas use only a trusted forwarded peer', async (t) => {
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const specPath = fixture(t, 'thirty-per-peer.json', (spec) => {
    (spec.limits as { unsigned: number }).unsigned = 30;
  });
  for (const trust of ['0', '1']) {
    const url = 'https://127.0.0.1:9100/one';
    const state = tlsDirectory(t);
    const door = await startFrontDoor(loadConfig({
      ...ok, PUBLIC_URL: url, LISTEN_PORT: '0', BRIDGE_SPEC: specPath, BRIDGE_URL: stub.url,
      DATA_DIR: join(state.dir, 'door'), TRUST_PROXY: trust,
    }));
    t.after(door.close);
    async function list(peer: string) {
      const reply = await fetch(door.url + '/one/mcp', {
        method: 'POST', headers: {
          'x-forwarded-for': peer, 'content-type': 'application/json',
          'mcp-protocol-version': '2025-06-18', accept: 'application/json, text/event-stream',
        },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list', params: {} }),
      });
      await reply.arrayBuffer();
      return reply.status;
    }
    for (let call = 0; call < 30; call++) assert.equal(await list('192.0.2.1'), 200);
    assert.equal(await list('192.0.2.1'), 429);
    assert.equal(await list('192.0.2.2'), trust === '1' ? 200 : 429);

    async function register(peer: string) {
      const reply = await fetch(door.url + '/one/reg', {
        method: 'POST', headers: {
          'x-forwarded-for': peer, 'x-forwarded-proto': 'https', 'content-type': 'application/json',
        },
        body: JSON.stringify({
          client_name: 'Registration quota test app', redirect_uris: [continuation],
          token_endpoint_auth_method: 'none', grant_types: ['authorization_code'], response_types: ['code'],
        }),
      });
      await reply.arrayBuffer();
      return reply.status;
    }
    for (let call = 0; call < 20; call++) assert.equal(await register('192.0.2.1'), 201);
    assert.equal(await register('192.0.2.1'), 429);
    assert.equal(await register('192.0.2.2'), trust === '1' ? 201 : 429);
  }
});

test('a bench door uses the protected fetch for a public client document', async (t) => {
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const tls = tlsDirectory(t);
  const issuer = 'https://bench.fittings.test/one';
  const clientId = 'https://client.fittings.test/document.json';
  const door = await startFrontDoor(loadConfig({
    ...ok, PUBLIC_URL: issuer, LISTEN_PORT: '0', BRIDGE_URL: stub.url,
    DATA_DIR: join(tls.dir, 'door'), BENCH_TOKEN: opaque(),
  }));
  t.after(door.close);
  const fetchUnmocked = globalThis.fetch;
  let fetches = 0;
  t.mock.method(globalThis, 'fetch', (input: string | URL | Request, init?: RequestInit) => {
    if (String(input) !== clientId) return fetchUnmocked(input, init);
    assert.ok(init && 'dispatcher' in init);
    fetches++;
    return Promise.resolve(Response.json({
      client_id: clientId, client_name: 'Document test client', redirect_uris: [continuation],
      token_endpoint_auth_method: 'none', grant_types: ['authorization_code'], response_types: ['code'],
    }));
  });
  const query = new URLSearchParams({
    client_id: clientId, redirect_uri: continuation, response_type: 'code', scope: 'account', state: opaque(),
    code_challenge: createHash('sha256').update(opaque()).digest('base64url'), code_challenge_method: 'S256',
    resource: issuer + '/mcp',
  });
  const response = await fetchUnmocked(door.url + '/one/auth?' + query, {
    headers: { 'x-forwarded-proto': 'https' }, redirect: 'manual',
  });
  await response.arrayBuffer();
  assert.equal(response.status, 303);
  assert.equal(fetches, 1);
});
