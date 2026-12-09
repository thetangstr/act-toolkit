import assert from 'node:assert/strict';
import { execFile, execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { promisify } from 'node:util';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';

const run = promisify(execFile);

async function loopbackPort(): Promise<number> {
  const socket = createServer();
  socket.listen(0, '127.0.0.1');
  await once(socket, 'listening');
  const bound = socket.address();
  assert(bound && typeof bound !== 'string');
  await new Promise<void>((resolve, reject) => socket.close((error) => error ? reject(error) : resolve()));
  return bound.port;
}

test('the check passes the connection rows', { timeout: 110_000 }, async (t) => {
  const directory = mkdtempSync(join(tmpdir(), 'aw-reach-connection-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const cert = join(directory, 'cert.pem');
  const key = join(directory, 'key.pem');
  execFileSync('openssl', [
    'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
    '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', key, '-out', cert,
  ], { stdio: 'ignore' });
  const stub = await startStubBusiness({ secret });
  t.after(stub.close);
  const token = randomBytes(32).toString('hex');
  const door = await startFrontDoor(loadConfig({
    ...ok, PUBLIC_URL: `https://127.0.0.1:${await loopbackPort()}`, BRIDGE_URL: stub.url,
    TLS_CERT_FILE: cert, TLS_KEY_FILE: key, BENCH_TOKEN: token, BENCH_ACCESS_TTL: '90',
  }));
  t.after(door.close);

  const ids = 'D1-1 a,D1-2 a,D1-2 b,D1-2 c,D1-2 d,D1-2 e,D1-3 a,D1-4 a,D1-5 c,X-hints,X-browser,X-conc';
  const output = join(directory, 'report');
  const { stdout } = await run('python3', [
    '-B', '../check/reach/reach.py', door.url + '/mcp', '--mode', 'bench', '--bench-token-env', 'AW_BENCH',
    '--only', ids, '--ca-file', cert, '--out', output,
  ], { env: { ...process.env, AW_BENCH: token }, timeout: 100_000 });
  t.diagnostic(stdout.trim());
  const report = JSON.parse(readFileSync(join(output, 'report.json'), 'utf8'));
  const rows: { id: string; level: string; status: string; supported?: boolean; gap: string | null }[] = report.checks;
  assert.deepEqual(rows.map((row) => row.id).sort(), ids.split(',').sort());
  assert.deepEqual(rows.filter((row) => row.status === 'fail'), []);
  assert.deepEqual(rows.filter((row) => row.status === 'error'), []);
  for (const row of rows) {
    assert.equal(row.level, 'script', row.id);
    const recorded = ['D1-1 a', 'D1-2 d'].includes(row.id) || row.id.startsWith('X-');
    assert.equal(row.status, recorded ? 'record' : 'pass', row.id);
    assert.equal(row.gap, row.id === 'D1-1 a' ? 'bench-port' : null, row.id);
    if (row.id === 'D1-2 d') assert.equal(row.supported, true);
  }
});
