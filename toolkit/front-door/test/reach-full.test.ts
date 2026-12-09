import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:https';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';
import { loopbackPort, opaque, tlsDirectory } from './signin.test.ts';

test('full starter reachability', { concurrency: 2 }, async (suite) => {
  await Promise.all(['cimd', 'dcr'].map((registration) =>
    suite.test(`the whole check passes with ${registration}`, { timeout: 900_000 }, async (t) => {
      const tls = tlsDirectory(t);
      const digest = join(tls.dir, 'records-digest');
      const stub = await startStubBusiness({ secret, digestFile: digest });
      t.after(stub.close);
      const benchToken = opaque();
      const origin = 'https://127.0.0.1:' + await loopbackPort();
      const door = await startFrontDoor(loadConfig({
        ...ok, PUBLIC_URL: origin, BRIDGE_URL: stub.url, TLS_CERT_FILE: tls.cert, TLS_KEY_FILE: tls.key,
        DATA_DIR: join(tls.dir, 'store'), BENCH_TOKEN: benchToken, BENCH_ACCESS_TTL: '90',
      }));
      t.after(door.close);
      const customers = join(tls.dir, 'customers.json');
      writeFileSync(customers, JSON.stringify({ customers: stub.customers }), { mode: 0o600 });

      const cimd: string[] = [];
      if (registration === 'cimd') {
        const callback = 'http://127.0.0.1:' + await loopbackPort() + '/callback';
        const documentPort = await loopbackPort();
        const clientId = `https://127.0.0.1:${documentPort}/client.json`;
        const document = createServer({ cert: tls.ca, key: readFileSync(tls.key) }, (request, response) => {
          if (request.method !== 'GET' || request.url !== '/client.json') {
            response.writeHead(404).end();
            return;
          }
          response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({
            client_id: clientId, redirect_uris: [callback], token_endpoint_auth_method: 'none',
            grant_types: ['authorization_code', 'refresh_token'], response_types: ['code'],
          }));
        });
        document.listen(documentPort, '127.0.0.1');
        await once(document, 'listening');
        t.after(() => new Promise<void>((resolve, reject) =>
          document.close((error) => error ? reject(error) : resolve())));
        cimd.push('--client-id-url', clientId);
      }
      const output = join(tls.dir, 'reach');
      const digestCmd = 'cat ' + "'" + digest.replaceAll("'", "'\\''") + "'";
      const child = spawn('python3', [
        '-B', '../check/reach/reach.py', door.url + '/mcp', '--mode', 'bench', '--bench-token-env', 'AW_BENCH',
        '--allow-register', '--registration', registration, ...cimd, '--customers-file', customers,
        '--withdraw', 'connections', '--records-digest-cmd', digestCmd, '--profile', 'starter',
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
      assert.equal(report.registration_methods_tried[registration], 'flow-passed');
      assert.equal(report.checks.find((row: { id: string }) => row.id === 'D1-5 b')?.status, 'pass');
    }),
  ));
});
