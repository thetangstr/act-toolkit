import assert from 'node:assert/strict';
import { test } from 'node:test';
import { describeRedirect, googleOnly, sanitizeClientName, strictHttpsMatch } from '../src/apps.ts';

const claude = 'https://claude.ai/api/mcp/auth_callback';
const google = 'https://oauth-redirect.googleusercontent.com/r/bench-user';
const bypasses = [
  'https://claude.ai.example.test/api/mcp/auth_callback',
  'https://fake-claude.ai/api/mcp/auth_callback',
  'https://CLAUDE.ai/api/mcp/auth_callback',
  ['https://user', 'claude.ai/api/mcp/auth_callback'].join('@'),
  'https://claude.ai:443/api/mcp/auth_callback',
  claude + '?q=1',
  claude + '#fragment',
  'https://claude.ai/api/mcp/%61uth_callback',
  'https://claude.ai/api/../api/mcp/auth_callback',
  'https://claude.ai./api/mcp/auth_callback',
  'http://claude.ai/api/mcp/auth_callback',
  claude + '-extra',
];

test('look-alike hosts, extra ports, userinfo, encoded and dot segments are refused', () => {
  assert.equal(strictHttpsMatch(claude, claude), true);
  for (const uri of bypasses) {
    assert.equal(strictHttpsMatch(uri, claude), false, uri);
    assert.equal(describeRedirect(uri).app, null, uri);
  }
  assert.deepEqual(describeRedirect(claude), { app: 'Claude', host: 'claude.ai' });
});

test('a client with a Google and a loopback address is not googleOnly', () => {
  assert.equal(googleOnly([google]), true);
  assert.equal(googleOnly([google, 'http://127.0.0.1:41001/callback']), false);
  assert.equal(googleOnly([google, 'https://oauth-redirect.googleusercontent.com.example.test/r/bench']), false);
  assert.equal(googleOnly([]), false);
});

test('client names lose control characters and stop at 40', () => {
  assert.equal(sanitizeClientName('\u0000App\n\u0085' + 'x'.repeat(45)), 'App' + 'x'.repeat(37));
  assert.equal(sanitizeClientName(42), '');
});
