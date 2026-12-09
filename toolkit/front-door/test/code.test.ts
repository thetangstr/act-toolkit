import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { statSync } from 'node:fs';
import { join } from 'node:path';
import { test, type TestContext } from 'node:test';
import { BridgeClient } from '../src/bridge.ts';
import { CodeStore, normalizeEmailCode } from '../src/code.ts';
import { loadConfig } from '../src/config.ts';
import { startFrontDoor } from '../src/server.ts';
import { startStubBusiness } from '../stub-business/server.ts';
import { ok, secret } from './helpers.ts';
import {
  begin, Browser, codePoint, lenientBusiness, loopbackPort, opaque, paddings, shown, submit, tlsDirectory,
  variants, watchBridge,
} from './signin.test.ts';

const callback = 'http://127.0.0.1:41001/callback';
const tenMinutes = 600_000;

export async function codeFixture(t: TestContext) {
  const tls = tlsDirectory(t);
  const mailboxFile = join(tls.dir, 'mailbox.jsonl');
  const digestFile = join(tls.dir, 'records-digest');
  const stub = await startStubBusiness({ secret, signin: 'email_code', mailboxFile, digestFile });
  t.after(stub.close);
  const origin = 'https://127.0.0.1:' + await loopbackPort();
  const benchToken = opaque();
  const door = await startFrontDoor(loadConfig({
    ...ok, PUBLIC_URL: origin, BRIDGE_URL: stub.url, BRIDGE_SPEC: 'stub-business/bridge-code.json',
    TLS_CERT_FILE: tls.cert, TLS_KEY_FILE: tls.key, DATA_DIR: join(tls.dir, 'store'),
    BENCH_TOKEN: benchToken, BENCH_ACCESS_TTL: '90',
  }));
  t.after(door.close);
  const browser = new Browser(origin, tls.ca);

  async function register() {
    const reply = await browser.postJson('/reg', {
      client_name: 'Code sign-in test app', redirect_uris: [callback], token_endpoint_auth_method: 'none',
      grant_types: ['authorization_code', 'refresh_token'], response_types: ['code'],
    });
    assert.equal(reply.status, 201);
    return reply.json().client_id as string;
  }

  return { tls, stub, mailboxFile, digestFile, benchToken, door, origin, browser, register };
}

type Page = Awaited<ReturnType<Browser['request']>>;
const sendCode = (browser: Browser, page: Page, username: string) =>
  submit(browser, page, '/signin', { username, action: 'send-code' });
const enterCode = (browser: Browser, page: Page, username: string, code: string) =>
  submit(browser, page, '/signin', { username, code });
const readCode = (mailboxFile: string, email: string) =>
  execFileSync('python3', ['stub-business/read-code.py', mailboxFile], { input: email + '\n', encoding: 'utf8' }).trim();

if (import.meta.main) {
  const email = 'code@example.test';

  test('"123 456" and "123-456" normalize and formatted codes verify', () => {
    assert.equal(normalizeEmailCode('123 456'), '123456');
    assert.equal(normalizeEmailCode('123-456'), '123456');
    const store = new CodeStore();
    for (const separator of [' ', '-']) {
      const request = 'request-' + separator;
      const code = store.issue(request, email);
      assert.ok(/^\d{6}$/.test(code));
      assert.equal(store.verify(request, email, code.slice(0, 3) + separator + code.slice(3)), 'ok');
    }
  });

  test('two requests for one address keep separate codes and consume them on success', () => {
    const store = new CodeStore();
    const first = store.issue('r1', email);
    const second = store.issue('r2', email);
    assert.equal(store.verify('r1', 'other@example.test', first), 'wrong');
    assert.equal(store.verify('r1', email, first), 'ok');
    assert.notEqual(store.verify('r1', email, first), 'ok');
    assert.equal(store.verify('r2', email, second), 'ok');
  });

  test('resend keeps the original expiry and the sixth wrong try is locked', () => {
    const store = new CodeStore();
    let code = store.issue('r1', email, 0);
    const wrong = () => code === '000000' ? '111111' : '000000';
    for (let i = 0; i < 3; i++) assert.equal(store.verify('r1', email, wrong(), i), 'wrong');
    code = store.issue('r1', email, 5);
    for (let i = 0; i < 2; i++) assert.equal(store.verify('r1', email, wrong(), 6 + i), 'wrong');
    assert.equal(store.verify('r1', email, wrong(), 9), 'locked');
    assert.equal(store.verify('r1', email, code, 10), 'locked');
    assert.equal(store.verify('r1', email, code, tenMinutes), 'expired');
  });

  test('resend inside ten minutes works; after ten minutes the page says start again', async (t) => {
    t.mock.timers.enable({ apis: ['Date'], now: Date.now() });
    const { tls, browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const { username } = stub.customers[0];
    const client = await register();
    const page = await begin(browser, origin, client).page();
    assert.match(page.html, /name="username"/);
    assert.doesNotMatch(page.html, /name="password"/);

    const fields = { username, action: 'send-code' };
    assert.equal((await submit(browser, page, '/signin', fields, 'https://foreign.example')).status, 403);
    assert.match((await sendCode(new Browser(origin, tls.ca), page, username)).html, /Start again from your assistant/);
    assert.equal(stub.mailbox.length, 0);
    const sent = await sendCode(browser, page, username);
    assert.equal(sent.status, 200);
    assert.match(sent.html, /Send again/);
    const firstCode = readCode(mailboxFile, username);
    t.mock.timers.tick(60_000);
    const resent = await sendCode(browser, sent, username);
    assert.equal(resent.status, 200);
    assert.equal(stub.mailbox.length, 2);
    const code = readCode(mailboxFile, username);
    const rejected = await enterCode(browser, resent, username, firstCode);
    assert.equal(rejected.status, 401);
    const signedIn = await enterCode(browser, rejected, username, code.slice(0, 3) + '-' + code.slice(3));
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);

    const other = new Browser(origin, tls.ca);
    const expiring = await sendCode(other, await begin(other, origin, client).page(), username);
    t.mock.timers.tick(tenMinutes);
    const expired = await sendCode(other, expiring, username);
    assert.match(expired.html, /Start again from your assistant/);
    assert.equal(stub.mailbox.length, 3);
  });

  test('an unknown address gets the same page and no error', async (t) => {
    const { browser, origin, register, stub } = await codeFixture(t);
    const client = await register();
    const knownEmail = stub.customers[0].username;
    const known = await sendCode(browser, await begin(browser, origin, client).page(), knownEmail);
    const unknownEmail = 'nobody@example.test';
    const unknown = await sendCode(browser, await begin(browser, origin, client).page(), unknownEmail);
    const visible = (page: Page, address: string) =>
      page.html.replace(/<input type="hidden"[^>]*>/g, '').replaceAll(address, '[email]');
    assert.equal(known.status, 200);
    assert.equal(unknown.status, known.status);
    assert.equal(visible(unknown, unknownEmail), visible(known, knownEmail));
    assert.doesNotMatch(unknown.html, /role="alert"/);
    assert.equal(stub.mailbox.some((message) => message.to === unknownEmail), false);
  });

  test('mail subject and first line match the page wording; the reader selects the newest mail for the address', async (t) => {
    const { browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const [a, b] = stub.customers;
    const client = await register();
    const page = await sendCode(browser, await begin(browser, origin, client).page(), a.username);
    await sendCode(browser, page, a.username);
    await sendCode(browser, await begin(browser, origin, client).page(), b.username);

    assert.match(page.html, /Your Stub Shop sign-in code/);
    assert.match(page.html, /name="code"/);
    const code = readCode(mailboxFile, a.username.toUpperCase());
    assert.ok(/^\d{6}$/.test(code));
    const mail = stub.mailbox.filter(({ to }) => to === a.username).at(-1);
    assert.ok(mail);
    assert.equal(mail.subject, 'Your Stub Shop sign-in code: ' + code);
    assert.equal(mail.text.split('\n')[0], mail.subject);
    assert.match(mail.text, /10 minutes/);
    assert.equal(statSync(mailboxFile).mode & 0o777, 0o600);
  });

  test('new account refused when spec.signin.new_accounts is false', async (t) => {
    const { browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const { username, id } = stub.customers[0];
    // A bridge that claims it just created a record must not get that customer signed in.
    t.mock.method(BridgeClient.prototype, 'resolveCustomer', async () => ({
      customer_id: id, email: username, display_name: 'Test Customer', created: true,
    }));
    const page = await sendCode(browser, await begin(browser, origin, await register()).page(), username);
    const reply = await enterCode(browser, page, username, readCode(mailboxFile, username));
    assert.equal(reply.status, 401);
    assert.doesNotMatch(reply.html, /Approve as/);
    assert.equal(reply.headers['set-cookie'], undefined);
  });

  test('wrong codes throttle the same address across requests and case changes', async (t) => {
    const { tls, browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const { username } = stub.customers[0];
    const client = await register();
    const open = async () => sendCode(browser, await begin(browser, origin, client).page(), username);
    let page = await open();
    let code = readCode(mailboxFile, username);
    for (let i = 0; i < 5; i++) {
      if (i === 3) {
        page = await open();
        code = readCode(mailboxFile, username);
      }
      page = await enterCode(browser, page, username.toUpperCase(), code === '000000' ? '111111' : '000000');
      assert.equal(page.status, 401);
    }
    assert.equal((await enterCode(browser, page, username, code)).status, 429);
    const other = new Browser(origin, tls.ca);
    const fresh = await sendCode(other, await begin(other, origin, client).page(), username);
    const resent = await sendCode(other, fresh, username);
    assert.equal(resent.status, 200);
    assert.equal((await enterCode(other, resent, username, readCode(mailboxFile, username))).status, 429);
  });

  test('after the address’s sends and guesses are spent, padded variants are refused like an unknown address and reach no bridge', async (t) => {
    const { tls, browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const seen = lenientBusiness(t);
    const { username } = stub.customers[0];
    const client = await register();
    let page = await begin(browser, origin, client).page();
    for (let i = 0; i < 10; i++) {
      page = await sendCode(browser, page, username);
      assert.equal(page.status, 200);
    }
    const code = readCode(mailboxFile, username);
    const wrong = code === '000000' ? '111111' : '000000';
    for (let i = 0; i < 5; i++) {
      page = await enterCode(browser, page, username, wrong);
      assert.equal(page.status, 401);
    }
    const unknownEmail = 'nobody@example.test';
    const unknown = await sendCode(browser, await begin(browser, origin, client).page(), unknownEmail);
    const visible = (reply: Page, address: string) =>
      reply.html.replace(/<input type="hidden"[^>]*>/g, '').replaceAll(address, '[email]');
    const delivered = stub.mailbox.length;
    seen.length = 0;
    const results = [];
    for (const padding of paddings) {
      const variant = username + padding;
      const jar = new Browser(origin, tls.ca);
      const sent = await sendCode(jar, await begin(jar, origin, client).page(), variant);
      const entered = await enterCode(jar, sent, variant, readCode(mailboxFile, username));
      results.push({
        padding: codePoint(padding), sent: sent.status, sentLikeUnknown: visible(sent, variant) === visible(unknown, unknownEmail),
        entered: entered.status, incorrect: /<p role="alert">Incorrect or unavailable sign-in code\.<\/p>/.test(entered.html),
      });
    }
    assert.deepEqual(results, paddings.map((padding) => ({
      padding: codePoint(padding), sent: unknown.status, sentLikeUnknown: true, entered: 401, incorrect: true,
    })));
    assert.deepEqual(seen.map(shown), [], 'no padded address reached the bridge');
    assert.equal(stub.mailbox.length, delivered);
  });

  test('a fullwidth-letter variant of the address shares its code windows', async (t) => {
    const { browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const seen = lenientBusiness(t);
    const { username } = stub.customers[0];
    const fullwidth = username.replace('c', '\uff43');
    const client = await register();
    let page = await sendCode(browser, await begin(browser, origin, client).page(), username);
    const code = readCode(mailboxFile, username);
    const wrong = code === '000000' ? '111111' : '000000';
    for (let i = 0; i < 5; i++) {
      page = await enterCode(browser, page, username, wrong);
      assert.equal(page.status, 401);
    }
    const variant = await sendCode(browser, await begin(browser, origin, client).page(), fullwidth);
    assert.equal(variant.status, 200);
    assert.equal((await enterCode(browser, variant, fullwidth, wrong)).status, 429, 'shared guess window');
    for (let i = 0; i < 8; i++) {
      page = await sendCode(browser, page, username);
      assert.equal(page.status, 200);
    }
    seen.length = 0;
    const locked = await sendCode(browser, await begin(browser, origin, client).page(), fullwidth);
    assert.equal(locked.status, 429, 'shared send window');
    assert.deepEqual(seen, []);
  });

  test('capital and fullwidth variants reach the bridge as the folded address and lock the plain address', async (t) => {
    const { tls, origin, register, stub, mailboxFile } = await codeFixture(t);
    const seen = watchBridge(t);
    const { username } = stub.customers[0];
    const [capitals, fullwidth] = variants(username);
    const client = await register();
    const jar = new Browser(origin, tls.ca);
    const sent = await sendCode(jar, await begin(jar, origin, client).page(), capitals);
    assert.equal(sent.status, 200);
    assert.deepEqual(seen.map(shown), [username], 'deliver-code receives the folded address');
    const signedIn = await enterCode(jar, sent, fullwidth, readCode(mailboxFile, username));
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);
    assert.deepEqual(seen.map(shown), [username, username], 'resolve-customer receives the folded address');

    const other = new Browser(origin, tls.ca);
    let page = await sendCode(other, await begin(other, origin, client).page(), username);
    const code = readCode(mailboxFile, username);
    const wrong = code === '000000' ? '111111' : '000000';
    for (let i = 0; i < 5; i++) {
      page = await enterCode(other, page, variants(username)[i % 2], wrong);
      assert.equal(page.status, 401);
    }
    assert.equal((await enterCode(other, page, username, code)).status, 429);
  });

  test('a code submission without a challenge leaves the full guess budget for a real code', async (t) => {
    const { tls, browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const { username } = stub.customers[0];
    const client = await register();
    const noChallenge = await begin(browser, origin, client).page();
    const refused = await enterCode(browser, noChallenge, username, '000000');
    assert.equal(refused.status, 401);
    const notice = /<p role="alert">Incorrect or unavailable sign-in code\.<\/p>/;
    assert.match(refused.html, notice);
    assert.equal(stub.mailbox.length, 0);

    const customer = new Browser(origin, tls.ca);
    let page = await sendCode(customer, await begin(customer, origin, client).page(), username);
    const code = readCode(mailboxFile, username);
    const wrong = code === '000000' ? '111111' : '000000';
    for (let i = 0; i < 4; i++) {
      page = await enterCode(customer, page, username, wrong);
      assert.equal(page.status, refused.status);
      assert.match(page.html, notice);
    }
    const signedIn = await enterCode(customer, page, username, code);
    assert.equal(signedIn.status, 200);
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);
  });

  test('a customer can correct their email while keeping both addresses’ existing attempt budgets', async (t) => {
    const { tls, browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const { username } = stub.customers[0];
    const typo = 'customer&a@example.test';
    const client = await register();
    const other = new Browser(origin, tls.ca);
    let previous = await begin(other, origin, client).page();
    for (let i = 0; i < 9; i++) {
      previous = await sendCode(other, previous, username);
      assert.equal(previous.status, 200);
    }

    let page = await sendCode(browser, await begin(browser, origin, client).page(), typo);
    assert.equal(page.status, 200);
    assert.match(page.html, /We sent it to customer&amp;a@example\.test/);
    const switchEmail = /<button name="action" value="switch">Use a different email<\/button>/;
    assert.match(page.html, switchEmail);
    for (let i = 0; i < 4; i++) {
      page = await enterCode(browser, page, typo, 'invalid');
      assert.equal(page.status, 401);
    }
    const emailForm = await submit(browser, page, '/approve', { action: 'switch' });
    assert.equal(emailForm.status, 200);
    assert.match(emailForm.html, /<input type="email" name="username"/);
    assert.doesNotMatch(emailForm.html, /name="code"/);

    const corrected = await sendCode(browser, emailForm, username);
    assert.equal(corrected.status, 200);
    assert.equal((await sendCode(browser, corrected, username)).status, 429);
    const signedIn = await enterCode(browser, corrected, username, readCode(mailboxFile, username));
    assert.equal(signedIn.status, 200);
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);

    const retried = await sendCode(other, await begin(other, origin, client).page(), typo);
    assert.equal(retried.status, 200);
    const lastGuess = await enterCode(other, retried, typo, 'invalid');
    assert.equal(lastGuess.status, 401);
    assert.equal((await enterCode(other, lastGuess, typo, 'invalid')).status, 429);
  });

  test('a verified code releases one delivery slot while unverified sends stay capped', async (t) => {
    const { tls, browser, origin, register, stub, mailboxFile } = await codeFixture(t);
    const { username } = stub.customers[0];
    const client = await register();
    let page = await begin(browser, origin, client).page();
    for (let i = 0; i < 10; i++) {
      page = await sendCode(browser, page, username);
      assert.equal(page.status, 200);
    }
    assert.equal((await sendCode(browser, page, username)).status, 429);
    assert.equal(stub.mailbox.length, 10);
    const signedIn = await enterCode(browser, page, username, readCode(mailboxFile, username));
    assert.match(signedIn.html, /Approve as customer-a@example\.test/);

    const other = new Browser(origin, tls.ca);
    const next = await sendCode(other, await begin(other, origin, client).page(), username);
    assert.equal(next.status, 200);
    assert.equal((await sendCode(other, next, username)).status, 429);
    assert.equal(stub.mailbox.length, 11);
  });
}
