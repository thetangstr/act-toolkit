import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { BridgeClient } from '../src/bridge.ts';
import { loadBridgeSpec, loadConfig } from '../src/config.ts';
import { createMcp } from '../src/mcp.ts';
import type { TokenLookup } from '../src/mcp.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret, specPath } from './helpers.ts';

const modern = '2026-07-28';
const legacy = ['2025-06-18', '2025-11-25'];
const toolNames = ['get_capabilities', 'get_my_account', 'list_my_bookings'];
const clientInfo = { name: 'bench', version: '1.0.0' };
const config = loadConfig(ok);
const spec = loadBridgeSpec(specPath);
const invalid = () => randomBytes(32).toString('hex');

async function fixture(t: TestContext, options: { failWith?: 500; chatgpt?: boolean; open?: boolean } = {}) {
  const stub = await startStubBusiness({ secret, failWith: options.failWith });
  t.after(stub.close);
  const [a, b] = stub.customers;
  const token = invalid();
  const rotatedToken = invalid();
  const unavailable = invalid();
  const lookup: TokenLookup = async (bearer) => {
    if (bearer === unavailable) return 'unavailable';
    return [token, rotatedToken].includes(bearer)
      ? { customerId: a.id, clientId: 'bench-client', redirectHost: 'example.test' } : null;
  };
  const handle = createMcp({
    config: { ...config, chatgptResultChallenge: options.chatgpt ?? false },
    spec: { ...spec, open_operation: options.open ?? true },
    bridge: new BridgeClient(stub.url, secret),
    lookup,
  });

  async function rpc(method: string, params: Record<string, unknown> = {},
    { revision = modern, headers: extra = {}, ip = '127.0.0.1' } = {}) {
    const headers = new Headers({
      'content-type': 'application/json', accept: 'application/json, text/event-stream', ...extra,
    });
    if (method !== 'initialize') headers.set('mcp-protocol-version', revision);
    if (revision === modern) {
      headers.set('mcp-method', method);
      if (method === 'tools/call') headers.set('mcp-name', String(params.name));
      params = { ...params, _meta: {
        'io.modelcontextprotocol/protocolVersion': revision,
        'io.modelcontextprotocol/clientInfo': clientInfo,
        'io.modelcontextprotocol/clientCapabilities': {},
      } };
    }
    const packet = { jsonrpc: '2.0', method, params,
      ...(method === 'notifications/initialized' ? {} : { id: 1 }) };
    const res = await handle(new Request(config.resource, {
      method: 'POST', headers, body: JSON.stringify(packet),
    }), { ip });
    const text = await res.text();
    const data = res.headers.get('content-type')?.includes('text/event-stream')
      ? text.split(/\r?\n/).find((line) => line.startsWith('data:'))?.slice(5) : text;
    return { res, text, body: data ? JSON.parse(data) : undefined };
  }

  const call = (name: string, bearer?: string, args = {}, extra: Record<string, string> = {}) =>
    rpc('tools/call', { name, arguments: args }, {
      headers: { ...extra, ...(bearer === undefined ? {} : { authorization: `Bearer ${bearer}` }) },
    });

  return { a, b, token, rotatedToken, unavailable, rpc, call, handle };
}

test('both legacy handshakes and the modern form list the same three tools', async (t) => {
  const { rpc, token } = await fixture(t);
  for (const revision of [modern, ...legacy]) {
    if (revision === modern) {
      const discovery = await rpc('server/discover');
      assert.deepEqual(discovery.body.result.supportedVersions, [modern]);
      assert.match(discovery.body.result.instructions, /sign-in.*get_capabilities.*already signed in.*account/i);
    } else {
      const { res, body } = await rpc('initialize', { protocolVersion: revision, capabilities: {}, clientInfo },
        { revision });
      assert.equal(res.status, 200);
      assert.equal(body.result.protocolVersion, revision);
      assert.match(body.result.instructions, /sign-in.*get_capabilities.*already signed in.*account/i);
      assert.equal((await rpc('notifications/initialized', {}, { revision })).res.status, 202);
    }
    const headerVariants: Record<string, string>[] = [{}, { authorization: `Bearer ${token}` }];
    for (const headers of headerVariants) {
      const { res, body } = await rpc('tools/list', {}, { revision, headers });
      assert.equal(res.status, 200);
      assert.equal(res.headers.has('mcp-session-id'), false);
      assert.equal(res.headers.has('set-cookie'), false);
      const tools = body.result.tools;
      assert.deepEqual(tools.map((tool: { name: string }) => tool.name), toolNames);
      for (const [index, tool] of tools.entries()) {
        const schemes = index === 0 ? [{ type: 'noauth' }] : [{ type: 'oauth2', scopes: ['account'] }];
        assert.deepEqual(tool.securitySchemes, schemes);
        assert.deepEqual(tool._meta.securitySchemes, schemes);
        assert.deepEqual(tool.annotations, { readOnlyHint: true, destructiveHint: false, openWorldHint: false });
        assert.equal(tool.inputSchema.type, 'object');
        assert.deepEqual(tool.inputSchema.properties ?? {}, {});
        assert.ok(tool.description);
      }
    }
    const account = await rpc('tools/call', { name: 'get_my_account', arguments: {} }, {
      revision, headers: { authorization: `Bearer ${token}` },
    });
    assert.equal(account.body.result.structuredContent.customer_id, 'customer-a');
  }
});

test('unsigned protected call is 401, not a 200 error', async (t) => {
  const { call, handle } = await fixture(t);
  const { res } = await call('get_my_account', undefined, {}, { cookie: 'bench_session=example' });
  assert.equal(res.status, 401);
  assert.match(res.headers.get('www-authenticate') ?? '', /resource_metadata="[^"]+"[, ]+scope="account"/);
  const batch = ['get_capabilities', 'get_my_account'].map((name, id) => ({
    jsonrpc: '2.0', id, method: 'tools/call', params: { name },
  }));
  const batchReply = await handle(new Request(config.resource, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(batch),
  }), { ip: '127.0.0.1' });
  assert.equal(batchReply.status, 401);
});

test('the flagged ChatGPT client gets a tool result challenge only for missing credentials', async (t) => {
  const { call } = await fixture(t, { chatgpt: true });
  const headers = { 'user-agent': 'openai-mcp/bench' };
  const { res, body } = await call('get_my_account', undefined, {}, headers);
  assert.equal(res.status, 200);
  assert.equal(body.result.isError, true);
  const [challenge] = body.result._meta['mcp/www_authenticate'];
  assert.match(challenge, /error="invalid_token", error_description="[^"]+", resource_metadata="[^"]+", scope="account"/);
  assert.equal((await call('get_my_account')).res.status, 401);
  assert.equal((await call('get_my_account', invalid(), {}, headers)).res.status, 401);
});

test('forged token is refused even on the open tool', async (t) => {
  const { call } = await fixture(t);
  const { res } = await call('get_capabilities', invalid());
  assert.equal(res.status, 401);
  assert.match(res.headers.get('www-authenticate') ?? '', /error="invalid_token"/);
});

test('lookup unavailable is 503 with Retry-After, never 401', async (t) => {
  const { call, unavailable } = await fixture(t);
  const { res } = await call('get_capabilities', unavailable);
  assert.equal(res.status, 503);
  assert.ok(Number(res.headers.get('retry-after')) > 0);
  assert.equal(res.headers.has('www-authenticate'), false);
});

test('bridge_down_read_is_error_not_401', async (t) => {
  const { call, token } = await fixture(t, { failWith: 500 });
  const { res, body, text } = await call('get_my_account', token);
  assert.equal(res.status, 200);
  assert.equal(body.result.isError, true);
  assert.doesNotMatch(text, /ECONN|stack|http:\/\//);
});

test('extra arguments cannot select another customer', async (t) => {
  const { a, b, call, token } = await fixture(t);
  const { body } = await call('get_my_account', token, { account_id: b.id });
  assert.equal(body.result.structuredContent.customer_id, a.id);
  const { connections } = body.result.structuredContent;
  assert.equal(connections, `${config.publicUrl}/connections`);
  assert.ok(body.result.content[0].text.includes(connections));
  const bookings = await call('list_my_bookings', token, { account_id: b.id });
  assert.equal(bookings.body.result.structuredContent.bookings[0].email, a.username);
});

test('capabilities tools equal tools/list names', async (t) => {
  const { call, token, rpc } = await fixture(t);
  const { body: list } = await rpc('tools/list');
  const { body } = await call('get_capabilities');
  assert.deepEqual(body.result.structuredContent, {
    business: 'Bench Fittings',
    tools: list.result.tools.map((tool: { name: string }) => tool.name),
    needs_sign_in: ['get_my_account', 'list_my_bookings'],
    will_not_do: ['Change business records'],
    limits: { signed: 60, unsigned: 120 },
    host: '127.0.0.1:0',
  });
  const signed = await call('get_capabilities', token);
  assert.match(signed.body.result.content[0].text, /this connection is signed in; get_my_account shows which account/i);
});

test('the spec can require sign-in for capabilities', async (t) => {
  const { call, rpc, token } = await fixture(t, { open: false });
  const { body } = await rpc('tools/list');
  assert.deepEqual(body.result.tools[0].securitySchemes, [{ type: 'oauth2', scopes: ['account'] }]);
  assert.equal((await call('get_capabilities')).res.status, 401);
  const signed = await call('get_capabilities', token);
  assert.deepEqual(signed.body.result.structuredContent.needs_sign_in, toolNames);
});

test('a signed rate limit survives token rotation and a change of peer', async (t) => {
  const { call, token, rotatedToken, rpc } = await fixture(t);
  for (let count = 0; count < 60; count++) {
    assert.equal((await call('get_capabilities', token)).res.status, 200);
  }
  const { res, body } = await rpc('tools/call', { name: 'get_capabilities' }, {
    headers: { authorization: `Bearer ${rotatedToken}` }, ip: '127.0.0.2',
  });
  assert.equal(res.status, 429);
  assert.ok(Number(res.headers.get('retry-after')) > 0);
  assert.equal(body.jsonrpc, '2.0');
  assert.equal(body.id, 1);
  assert.ok(body.error);
  assert.equal((await call('get_capabilities')).res.status, 200);
});

test('browser GET of /mcp is an HTML page carrying the test-business line', async (t) => {
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const door = await startFrontDoor(loadConfig({ ...ok, BRIDGE_URL: stub.url }));
  t.after(door.close);
  for (const path of ['/mcp', '/']) {
    const page = await fetch(door.url + path, { headers: { accept: 'text/html' } });
    assert.equal(page.status, 200);
    assert.match(page.headers.get('content-type') ?? '', /^text\/html/);
    const html = await page.text();
    assert.match(html, /Test business\. Synthetic data\. Not a real company\./);
    assert.ok(html.includes(config.resource));
    assert.match(html, /menu names change/i);
  }
  const stream = await fetch(door.url + '/mcp', { headers: { accept: 'text/event-stream' } });
  assert.equal(stream.status, 405);
  await stream.arrayBuffer();

  for (const path of ['/.well-known/oauth-protected-resource', '/.well-known/oauth-protected-resource/mcp']) {
    const metadata = await fetch(door.url + path);
    assert.equal(metadata.status, 200);
    assert.deepEqual(await metadata.json(), {
      resource: config.resource, authorization_servers: [config.publicUrl],
      resource_name: 'Bench Fittings', scopes_supported: ['account'], bearer_methods_supported: ['header'],
    });
  }
  assert.equal((await fetch(door.url + '/.well-known/agents-welcomed-bench')).status, 404);
});

test('no log line contains the bearer token or an argument', async (t) => {
  const { call, token, a, b } = await fixture(t);
  const sensitive = 'synthetic-argument-value';
  const lines: string[] = [];
  const write = process.stdout.write;
  const capture = t.mock.method(process.stdout, 'write', (...args: unknown[]) => {
    const line = args[0];
    if (typeof line === 'string' && line.startsWith('{"time":')) {
      lines.push(line);
      return true;
    }
    return Reflect.apply(write, process.stdout, args);
  });
  try {
    assert.equal((await call('get_my_account', token, { account_id: b.id, note: sensitive })).res.status, 200);
  } finally {
    capture.mock.restore();
  }
  assert.equal(lines.length, 1);
  for (const value of [token, a.id, b.id, sensitive]) assert.ok(!lines[0].includes(value));
  const logged = JSON.parse(lines[0]);
  assert.deepEqual(Object.keys(logged).sort(), [
    'client_id', 'customer_hash', 'method', 'operation', 'origin_present', 'outcome',
    'redirect_host', 'revision', 'time', 'ua_family',
  ]);
  assert.equal(logged.operation, 'get_my_account');
  assert.equal(logged.revision, modern);
  assert.equal(logged.client_id, 'bench-client');
  assert.equal(logged.redirect_host, 'example.test');
  assert.match(logged.customer_hash, /^[a-f0-9]+$/);
});
