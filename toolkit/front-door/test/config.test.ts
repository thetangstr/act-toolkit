import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { loadBridgeSpec, loadConfig, SpecError } from '../src/config.ts';
import { fixture, ok, secret, specPath } from './helpers.ts';

test('public url must be https with no trailing slash', () => {
  assert.throws(() => loadConfig({ ...ok, PUBLIC_URL: 'http://127.0.0.1:8443' }), /PUBLIC_URL/);
  assert.throws(() => loadConfig({ ...ok, PUBLIC_URL: 'https://127.0.0.1:8443/' }), /PUBLIC_URL/);
});

test('bench and proxy settings come from the environment', () => {
  const config = loadConfig({
    ...ok, BENCH_TOKEN: secret, BENCH_ACCESS_TTL: '90', BENCH_SESSION_UNTIL: '1800000000',
  });
  assert.equal(config.resource, 'https://127.0.0.1:0/mcp');
  assert.equal(config.trustProxy, true);
  assert.deepEqual(config.bench, { token: secret, accessTtl: 90, sessionUntil: 1800000000 });
  assert.throws(() => loadConfig({ ...ok, TLS_CERT_FILE: '/tmp/example.pem' }), /TLS_KEY_FILE/);
});

test('stub spec loads', () => {
  assert.equal(loadBridgeSpec(specPath).limits.signed, 60);
});

const SHARED = join(import.meta.dirname, '../../office-hours/tests/fixtures');
const INVALID = join(SHARED, 'bridge-invalid');

test('every shared invalid bridge fixture is rejected on the intended field', async (t) => {
  const expected = JSON.parse(readFileSync(join(SHARED, 'bridge-invalid-fields.json'), 'utf8'));
  const files = readdirSync(INVALID).filter((file) => file.endsWith('.json'));
  assert.deepEqual(files.sort(), Object.keys(expected).sort());
  for (const [file, pointer] of Object.entries<string>(expected)) {
    await t.test(file, () => {
      const field = pointer.slice(1).replaceAll(/\/(\d+)/g, '[$1]').replaceAll('/', '.');
      assert.throws(() => loadBridgeSpec(join(INVALID, file)), (error) => {
        assert.ok(error instanceof SpecError);
        assert.equal(error.message.split(':', 1)[0], field);
        return true;
      });
    });
  }
});

test('the shared spec with a read requirement loads', () => {
  const spec = loadBridgeSpec(join(SHARED, 'valid', 'bridge.json'));
  assert.equal(spec.operations[0].name, 'list_my_bookings');
  assert.equal(spec.operations[0].path, '/agent-bridge/customers/{customer_id}/bookings');
});

test('the stub business spec loads with no open blockers', () => {
  assert.deepEqual(loadBridgeSpec('stub-business/bridge.json').open_blocking, []);
});

test('spec_with_open_blocker_refuses_to_start', (t) => {
  const path = fixture(t, 'open-blocker.json', (spec) => { spec.open_blocking = ['OH-04']; });
  assert.throws(() => loadBridgeSpec(path), /OH-04/);
});

test('password method needs verify_password', (t) => {
  const path = fixture(t, 'password-no-call.json', (spec) => {
    delete (spec.calls as Record<string, unknown>).verify_password;
  });
  assert.throws(() => loadBridgeSpec(path), /verify_password/);
});

test('an operation path may hold only {customer_id}', (t) => {
  const path = fixture(t, 'path-with-arg.json', (spec) => {
    (spec.operations as Record<string, unknown>[])[0].path = '/agent-bridge/customers/{customer_id}/{arg}';
  });
  assert.throws(() => loadBridgeSpec(path), /operations\[0\]\.path/);
});

test('spec rejects real contact information in prose', (t) => {
  const path = fixture(t, 'contact.json', (spec) => {
    (spec.operations as Record<string, unknown>[])[0].description = 'Orders at 173 Example Street';
  });
  assert.throws(() => loadBridgeSpec(path), /operations\[0\]\.description/);
});
