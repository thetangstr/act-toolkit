import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { codeFixture } from './code.test.ts';
import { opaque } from './signin.test.ts';

const quote = (path: string) => "'" + path.replaceAll("'", "'\\''") + "'";

test('the check passes with --signin code', { timeout: 900_000 }, async (t) => {
  const { tls, stub, door, mailboxFile, digestFile, benchToken } = await codeFixture(t);
  const customers = join(tls.dir, 'customers.json');
  writeFileSync(customers, JSON.stringify({
    customers: stub.customers.map(({ username, id, expected }) => ({ username, id, expected })),
  }), { mode: 0o600 });
  const output = join(tls.dir, 'reach');
  const child = spawn('python3', [
    '-B', '../check/reach/reach.py', door.url + '/mcp', '--mode', 'bench', '--bench-token-env', 'AW_BENCH',
    '--allow-register', '--registration', 'dcr', '--customers-file', customers,
    '--signin', 'code', '--code-cmd', 'python3 stub-business/read-code.py ' + quote(mailboxFile),
    '--withdraw', 'connections', '--records-digest-cmd', 'cat ' + quote(digestFile), '--profile', 'starter',
    '--site-cookie-env', 'AW_SITE_COOKIE', '--ca-file', tls.cert, '--out', output,
  ], {
    env: { ...process.env, AW_BENCH: benchToken, AW_SITE_COOKIE: 'site_session=synthetic-' + opaque() },
    stdio: ['ignore', 'pipe', 'pipe'], signal: t.signal,
  });
  let stdout = '';
  let stderr = '';
  child.stdout.setEncoding('utf8').on('data', (chunk) => { stdout += chunk; });
  child.stderr.setEncoding('utf8').on('data', (chunk) => { stderr += chunk; });
  const [status] = await once(child, 'close');
  t.diagnostic(stdout.trim());
  assert.equal(status, 0, stdout + stderr);
  const report = JSON.parse(readFileSync(join(output, 'report.json'), 'utf8'));
  assert.equal(report.registration_methods_tried.dcr, 'flow-passed');
  assert.equal(report.checks.find((row: { id: string }) => row.id === 'D1-5 b')?.status, 'pass');
});
