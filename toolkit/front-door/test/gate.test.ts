import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadBridgeSpec, loadConfig } from '../src/config.ts';
import { bearerChallenge, callsProtectedTool, isChatGptClient, Limiter, originAllowed } from '../src/gate.ts';
import { ok, specPath } from './helpers.ts';

const spec = loadBridgeSpec(specPath);
const config = loadConfig(ok);
const call = (name: string) => ({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name } });

test('a batch with one protected call is protected', () => {
  assert.equal(callsProtectedTool([call('get_capabilities'), call('get_my_account')], spec), true);
  assert.equal(callsProtectedTool(call('list_my_bookings'), spec), true);
  assert.equal(callsProtectedTool(call('get_capabilities'), spec), false);
  assert.equal(callsProtectedTool(call('get_capabilities'), { ...spec, open_operation: false }), true);
  assert.equal(callsProtectedTool([null, { method: 'tools/list' }], spec), false);
});

test('challenge carries pointer and scope', () => {
  assert.match(bearerChallenge(config),
    /^Bearer .*resource_metadata="https:\/\/127\.0\.0\.1:\d+\/\.well-known\/oauth-protected-resource\/mcp".*scope="account"/);
  assert.match(bearerChallenge(config, { code: 'invalid_token', description: 'A "quote" and a \\ slash' }),
    /error="invalid_token", error_description="A \\"quote\\" and a \\\\ slash"/);
});

test('limiter counts per key and reports retry-after', () => {
  const limiter = new Limiter();
  for (let count = 0; count < 60; count++) {
    assert.deepEqual(limiter.check('first', 60, 1000), { ok: true });
  }
  assert.deepEqual(limiter.check('first', 60, 60_001), { ok: false, retryAfter: 1 });
  assert.deepEqual(limiter.check('second', 60, 60_001), { ok: true });
  limiter.sweep(61_000);
  assert.deepEqual(limiter.check('first', 60, 61_000), { ok: true });
});

test('only the pinned and absent Origin are allowed', () => {
  assert.equal(originAllowed(undefined, config), true);
  assert.equal(originAllowed('https://127.0.0.1:0', config), true);
  assert.equal(originAllowed('null', config), false);
  assert.equal(originAllowed('https://example.test', config), false);
});

test('the ChatGPT exception requires the maker user-agent prefix', () => {
  assert.equal(isChatGptClient('openai-mcp/bench'), true);
  assert.equal(isChatGptClient('Mozilla/5.0 openai-mcp/bench'), false);
  assert.equal(isChatGptClient(undefined), false);
});
