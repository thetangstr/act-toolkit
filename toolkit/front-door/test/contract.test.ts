import assert from 'node:assert/strict';
import { test, type TestContext } from 'node:test';
import { startStubBusiness } from '../stub-business/server.ts';
import { runPy, secret, specPath, temporaryJson } from './helpers.ts';

async function checkStub(t: TestContext, crossAccounts: boolean) {
  const stub = await startStubBusiness({ secret, crossAccounts });
  t.after(stub.close);
  return runPy('bridge-contract-test.py', stub.url, '--secret-env', 'CONTRACT_BRIDGE_SECRET',
    '--customers-file', temporaryJson(t, 'customers.json', stub.customers), '--spec', specPath);
}

test('the stub passes the contract test', async (t) => {
  const result = await checkStub(t, false);
  assert.equal(result.status, 0, result.stdout + result.stderr);
});

test('a stub that answers A with B fails it', async (t) => {
  const result = await checkStub(t, true);
  assert.equal(result.status, 1);
  assert.match(result.stdout, /customer 1.*account.*customer 2/);
  assert.match(result.stdout, /customer 1.*bookings.*customer 2/);
});
