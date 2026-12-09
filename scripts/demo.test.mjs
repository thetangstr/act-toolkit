// Runs the 60-second demo with the desk bundled in desk/. Set ACT_DESK_REPO to a desk repository
// that has the pinned commit to also run it with --desk-repo.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

const demo = join(import.meta.dirname, 'demo.sh');
const repository = join(import.meta.dirname, '..');

function run(args, env = {}) {
  return spawnSync(demo, args, { encoding: 'utf8', env: { ...process.env, ...env }, timeout: 120_000 });
}

function emptyRepository(t) {
  const directory = mkdtempSync(join(tmpdir(), 'act-demo-test-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const git = (...args) => assert.equal(spawnSync('git', args, { cwd: directory }).status, 0);
  git('init', '-q');
  git('-c', 'user.name=Demo Test', '-c', 'user.email=demo@example.test', '-c', 'commit.gpgsign=false',
    '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '--allow-empty', '-m', 'Not the desk');
  return directory;
}

test('a missing desk repository is explained', () => {
  const result = run(['--desk-repo', join(tmpdir(), 'no-such-act-desk')]);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /is not a git repository/);
});

test('a desk repository without the pinned commit is explained', (t) => {
  const result = run(['--desk-repo', emptyRepository(t)]);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /does not have the pinned desk commit [0-9a-f]{40}/);
});

// A copy of the scripts beside a desk/ folder that is missing or holds another commit.
function scriptsBeside(t, commit) {
  const directory = mkdtempSync(join(tmpdir(), 'act-demo-test-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  cpSync(import.meta.dirname, join(directory, 'scripts'), { recursive: true, filter: (path) => !path.endsWith('__pycache__') });
  if (commit) {
    mkdirSync(join(directory, 'desk', 'actdesk'), { recursive: true });
    writeFileSync(join(directory, 'desk', 'COMMIT'), `${commit}\n`);
  }
  return join(directory, 'scripts', 'demo.sh');
}

test('a missing bundled desk is explained, with the way around it', (t) => {
  const result = spawnSync(scriptsBeside(t), [], { encoding: 'utf8', timeout: 120_000 });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /No bundled desk/);
  assert.match(result.stderr, /--desk-repo PATH/);
});

test('a bundled desk that is not the pinned commit is refused', (t) => {
  const result = spawnSync(scriptsBeside(t, '0'.repeat(40)), [], { encoding: 'utf8', timeout: 120_000 });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /desk\/ holds desk commit 0{40}, but this toolkit pins [0-9a-f]{40}/);
});

test('an unknown option prints the usage', () => {
  const result = run(['--nope']);
  assert.equal(result.status, 2);
  assert.match(result.stderr, /Usage: scripts\/demo\.sh/);
});

function assertBooked(args) {
  const started = Date.now();
  const result = run(args);
  const seconds = (Date.now() - started) / 1000;
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.ok(seconds < 60, `took ${seconds} s`);
  const out = result.stdout;
  for (const step of [/What can I book\?/, /Customer: "Yes/, /Assistant passes on: yes/, /Desk: Booked/]) {
    assert.match(out, step);
  }
  assert.ok(out.indexOf('Please say yes to confirm') < out.indexOf('Customer: "Yes'), 'the terms come before the yes');
  const booked = out.match(/booking ID (apt_\d+)/);
  assert.ok(booked, 'the desk gave a booking ID');
  const record = out.split("The fake shop's own record")[1] ?? '';
  assert.match(record, new RegExp(`id: ${booked[1]}\\b`), 'the fake shop has the same booking');
  assert.match(record, /service: Tire rotation/);
  assert.match(record, /cancelled: no/);
  assert.match(out, /Stopped the desk, the test assistant and the fake shop\./);
  return out;
}

test('with no options, the demo books through the bundled desk and the fake shop records it, in under 60 seconds', () => {
  const out = assertBooked([]);
  assert.doesNotMatch(out, /Getting the desk|clone/i, 'nothing is fetched');
});

test('the bundled desk is the commit this toolkit pins', () => {
  const pin = readFileSync(join(import.meta.dirname, 'export-toolkit.sh'), 'utf8').match(/^pinned_desk_commit=([0-9a-f]{40})$/m)?.[1];
  assert.ok(pin, 'export-toolkit.sh pins a desk commit');
  assert.equal(readFileSync(join(repository, 'desk', 'COMMIT'), 'utf8').trim(), pin);
});

test('with --desk-repo, the demo books through that repository at the pin',
  { skip: !process.env.ACT_DESK_REPO && 'set ACT_DESK_REPO' }, () => {
    assertBooked(['--desk-repo', process.env.ACT_DESK_REPO]);
  });

test('an inherited proxy is ignored: the demo still books and the proxy gets no request', async (t) => {
  let requests = 0;
  const proxy = createServer((request, response) => {
    requests += 1;
    response.writeHead(403).end('rejected by the test proxy');
  });
  proxy.on('connect', (request, socket) => {
    requests += 1;
    socket.end('HTTP/1.1 403 Forbidden\r\n\r\n');
  });
  proxy.listen(0, '127.0.0.1');
  await once(proxy, 'listening');
  t.after(() => proxy.close());
  const url = `http://127.0.0.1:${proxy.address().port}`;
  const env = { ...process.env, HTTP_PROXY: url, http_proxy: url, HTTPS_PROXY: url, https_proxy: url, ALL_PROXY: url, all_proxy: url };
  for (const name of ['NO_PROXY', 'no_proxy']) delete env[name];
  const child = spawn(demo, [], { env });
  let out = '';
  child.stdout.on('data', (chunk) => { out += chunk; });
  child.stderr.on('data', (chunk) => { out += chunk; });
  const timer = setTimeout(() => child.kill(), 120_000);
  const [status] = await once(child, 'close');
  clearTimeout(timer);
  assert.equal(status, 0, out);
  assert.match(out, /Desk: Booked/);
  assert.match(out, /id: apt_\d+/);
  assert.equal(requests, 0, 'the proxy got no request');
});
