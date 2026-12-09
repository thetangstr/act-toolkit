import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { TestContext } from 'node:test';

export const secret = randomBytes(32).toString('hex');
export const specPath = 'stub-business/bridge.json';
export const ok = {
  PUBLIC_URL: 'https://127.0.0.1:0',
  BRIDGE_SPEC: specPath,
  BRIDGE_URL: 'http://127.0.0.1:1',
  BRIDGE_SECRET: secret,
  COOKIE_KEYS: randomBytes(32).toString('hex'),
  DATA_DIR: tmpdir(),
  TRUST_PROXY: '1',
};

export function fixture(t: TestContext, name: string, change: (spec: Record<string, unknown>) => void) {
  const spec = JSON.parse(readFileSync(specPath, 'utf8'));
  change(spec);
  return temporaryJson(t, name, spec);
}

export function temporaryJson(t: TestContext, name: string, value: unknown) {
  const directory = mkdtempSync(join(tmpdir(), 'aw-front-door-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const path = join(directory, name);
  writeFileSync(path, JSON.stringify(value), { mode: 0o600 });
  return path;
}

// Keep the Node event loop free to serve the child process's bridge requests.
export function runPy(script: string, ...args: string[]) {
  return new Promise<{ status: number | null; stdout: string; stderr: string }>((resolve, reject) => {
    const child = spawn('python3', [script, ...args], {
      env: { ...process.env, CONTRACT_BRIDGE_SECRET: secret },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.setEncoding('utf8').on('data', (chunk) => { stdout += chunk; });
    child.stderr.setEncoding('utf8').on('data', (chunk) => { stderr += chunk; });
    child.once('error', reject);
    child.once('close', (status) => resolve({ status, stdout, stderr }));
  });
}
