import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { startFrontDoor } from '../src/server.ts';
import { FileStore } from '../src/store.ts';
import { begin, call, fixture, signin } from './signin.test.ts';

test('grants_survive_restart', async (t) => {
  const { a, browser, config, door, issue, register } = await fixture(t);
  const token = (await issue(await register(), a)).access_token;
  await door.close();
  const restarted = await startFrontDoor(config);
  t.after(restarted.close);
  assert.equal((await call(browser, token)).status, 200);
  const store = new FileStore(config.dataDir);
  assert.equal(await store.lookupAccessToken(token, config.resource + '/other'), null);
});

test('stale_request_after_restart_shows_start_again', async (t) => {
  const { a, browser, config, door, origin, register } = await fixture(t);
  const flow = begin(browser, origin, await register());
  const page = await signin(browser, await flow.page(), a);
  assert.equal(page.status, 200);
  assert.match(page.html, /Approve as/);
  const pending = await flow.response;
  assert.ok(pending.headers.location);
  await door.close();
  const restarted = await startFrontDoor(config);
  t.after(restarted.close);
  const reply = await browser.request(pending.headers.location);
  assert.equal(reply.status, 200);
  assert.match(reply.html, /Start again from your assistant/);
});

test('the store on disk holds no token, code or cookie value from the run', async (t) => {
  const { a, browser, config, issue, register } = await fixture(t);
  const { access_token, refresh_token, code } = await issue(await register(), a, undefined, browser);
  const pageValue = browser.pageCookie().split('=')[1];
  assert.ok(pageValue);
  const secrets = [access_token, refresh_token, code, pageValue, a.password, config.bridgeSecret,
    ...config.cookieKeys];
  const paths = readdirSync(config.dataDir, { recursive: true, withFileTypes: true });
  assert.ok(paths.some((path) => path.isFile()));
  for (const path of paths.filter((entry) => entry.isFile())) {
    const contents = readFileSync(join(path.parentPath, path.name), 'utf8');
    assert.ok(secrets.every((value) => !contents.includes(value)), 'a raw credential reached the store');
  }
});
