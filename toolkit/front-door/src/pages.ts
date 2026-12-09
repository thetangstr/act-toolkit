import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { describeRedirect, sanitizeClientName } from './apps.ts';
import type { Provider } from './authz.ts';
import { BridgeClient } from './bridge.ts';
import type { Customer } from './bridge.ts';
import { CodeStore, codeLifetimeMinutes, codeMaxAttempts } from './code.ts';
import type { BridgeSpec, Config } from './config.ts';
import { originAllowed, rpcObject } from './gate.ts';
import { logRequest } from './log.ts';
import { operationsFor, userAgentFamily } from './mcp.ts';
import type { FileStore } from './store.ts';

const connectionsSignIn = 'connections-signin';
const opaque = () => randomBytes(32).toString('base64url');
const pageLifetime = 3600;
const failureWindow = 15 * 60 * 1000;
const codeSendLimit = 10;
const stale = 'This request has expired. Start again from your assistant.';
const temporary = 'Sign-in is temporarily unavailable. Try again shortly.';
const incorrectCode = 'Incorrect or unavailable sign-in code.';
const epoch = () => Math.floor(Date.now() / 1000);
const secretHash = (value: string) => createHash('sha256').update(value).digest();
// A business's own code may strip any of these, so the door refuses them rather than depend on its rules.
const refusedCharacter = /[\p{White_Space}\p{Z}\p{Cc}\p{Cf}]/u;
const acceptable = (identifier: string) =>
  identifier.length > 0 && identifier.length <= 254 && !refusedCharacter.test(identifier);
const folded = (identifier: string) => identifier.normalize('NFKC').toLowerCase();

type Session = { id: string; until: number; customer?: Customer; version: string };
type CodeChallenge = { email: string; key: string; store: CodeStore; deliveryWindow: Failures };
type Pending = {
  id: string; owner: string; until: number; form: string; interactionCookie: string;
  resumeCookie: string; redirect: string; clientName: string; busy: boolean;
  code?: CodeChallenge;
};
type Failures = { until: number; count: number; inFlight: number };

const escaped: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const html = (value: string) => value.replace(/[&<>"']/g, (character) => escaped[character]);
const hidden = (name: string, value: string) => `<input type="hidden" name="${name}" value="${html(value)}">`;

function pageHeaders(nonce?: string): Record<string, string> {
  const script = nonce ? ` script-src 'nonce-${nonce}';` : '';
  return {
    'Content-Type': 'text/html; charset=utf-8',
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; base-uri 'none';" + script,
    'X-Frame-Options': 'DENY',
  };
}

function sendPage(response: ServerResponse, status: number, body: string, nonce?: string): void {
  response.writeHead(status, pageHeaders(nonce)).end(body);
}

function cookieValue(request: IncomingMessage, name: string) {
  const prefix = name + '=';
  return request.headers.cookie?.split(/;\s*/).find((cookie) => cookie.startsWith(prefix))?.slice(prefix.length);
}

function savePageCookie(response: ServerResponse, session: Session, pageCookie: string): void {
  const cookies = response.getHeader('Set-Cookie');
  const existing = cookies === undefined ? [] : Array.isArray(cookies) ? cookies : [String(cookies)];
  response.setHeader('Set-Cookie', [...existing,
    `${pageCookie}=${session.id}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=${pageLifetime}`]);
}

function providerCookie(response: ServerResponse, name: string): string {
  const header = response.getHeader('Set-Cookie');
  const cookies = Array.isArray(header) ? header : typeof header === 'string' ? [header] : [];
  return cookies.map((cookie) => cookie.split(';', 1)[0])
    .filter((cookie) => cookie.startsWith(name + '=') || cookie.startsWith(name + '.sig=')).join('; ');
}

async function readBody(request: IncomingMessage): Promise<string | null> {
  let size = 0;
  const chunks: Buffer[] = [];
  for await (const chunk of request.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > 16 * 1024) {
      request.resume();
      return null;
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

export function createPages({ config, spec, bridge, provider, store }:
  { config: Config; spec: BridgeSpec; bridge: BridgeClient; provider: Provider; store: FileStore }) {
  const tools = operationsFor(spec);
  const passwordEnabled = spec.signin.methods.includes('password');
  const codeEnabled = spec.signin.methods.includes('email_code');
  const sessions = new Map<string, Session>();
  const pending = new Map<string, Pending>();
  const failures = new Map<string, Failures>();
  const bridgeAuth = secretHash('Bearer ' + config.bridgeSecret);
  const callback = provider.callback();
  const origin = new URL(config.publicUrl).origin;
  const prefix = config.company ? '/' + config.company : '';
  const pageCookie = '__Host-aw_page' + (config.company ? '_' + config.company : '');
  let sweepAt = 0;

  function sweep() {
    const now = epoch();
    if (now < sweepAt) return;
    sweepAt = now + 60;
    for (const [id, item] of sessions) if (item.until <= now) sessions.delete(id);
    for (const [id, item] of pending) if (item.until <= now) pending.delete(id);
    for (const [id, item] of failures) if (item.until <= Date.now() && !item.inFlight) failures.delete(id);
  }

  function wrap(title: string, content: string): string {
    const bench = config.bench || spec.business.test_business
      ? '<p>Test business. Synthetic data. Not a real company.</p>' : '';
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" `
      + `content="width=device-width, initial-scale=1"><title>${html(title)}</title></head>`
      + `<body><main>${bench}${content}</main></body></html>`;
  }

  function sessionFor(request: IncomingMessage) {
    const session = sessions.get(cookieValue(request, pageCookie) ?? '');
    return session && session.until > epoch() ? session : undefined;
  }

  function startSession(response: ServerResponse): Session {
    const session = { id: opaque(), version: opaque(), until: epoch() + pageLifetime };
    sessions.set(session.id, session);
    savePageCookie(response, session, pageCookie);
    return session;
  }

  function formToken(session: Session, purpose: string) {
    return createHmac('sha256', session.version).update(purpose).digest('base64url');
  }

  const valid = (submitted: string | null, expected: string) =>
    submitted !== null && timingSafeEqual(secretHash(submitted), secretHash(expected));

  const formNotice = (message?: string) => message ? '<p role="alert">' + html(message) + '</p>' : '';

  function passwordForm(path: '/signin' | '/connections', fields: string): string {
    if (!passwordEnabled) return '';
    return `<form method="post" action="${prefix}${path}">${fields}<label>${html(spec.signin.identifier.label)}`
      + '<input name="username" autocomplete="username" required></label> '
      + '<label>Password<input type="password" name="password" autocomplete="current-password" required></label> '
      + '<button>Sign in</button></form>';
  }

  function codeForm(fields: string, challenge?: CodeChallenge): string {
    if (!codeEnabled) return '';
    const form = `<form method="post" action="${prefix}/signin">${fields}`;
    if (!challenge) {
      return form + '<label>Email<input type="email" name="username" autocomplete="email" required></label> '
        + '<button name="action" value="send-code">Send sign-in code</button></form>';
    }
    const subject = html(`Your ${spec.business.name} sign-in code:`);
    return `<p>We sent it to ${html(challenge.email)}.</p>`
      + `<p>If the address has an account, look for an email with the subject <strong>${subject}</strong> `
      + 'followed by six digits.</p>' + form + hidden('username', challenge.email)
      + '<label>Sign-in code<input name="code" inputmode="numeric" autocomplete="one-time-code" required></label> '
      + '<button>Sign in</button> <button name="action" value="send-code" formnovalidate>Send again</button></form>';
  }

  function show(item: Pending, session: Session, message?: string) {
    const { app, host } = describeRedirect(item.redirect);
    const name = sanitizeClientName(item.clientName);
    const label = app ?? (name ? 'an app calling itself ' + name : 'an app');
    const notice = formNotice(message);
    const heading = `<h1>Return to ${html(host)}</h1><p>Connect ${html(spec.business.name)} to ${html(label)}.</p>`;
    const fields = (token: string) => hidden('request', item.id) + hidden('form_token', token);
    const approveFields = fields(formToken(session, item.id));
    if (!session.customer) {
      const signInFields = fields(item.form);
      const login = (item.code ? '' : passwordForm('/signin', signInFields)) + codeForm(signInFields, item.code);
      const switchEmail = item.code ? '<button name="action" value="switch">Use a different email</button> ' : '';
      return { body: wrap('Sign in', heading + notice + login
        + `<form method="post" action="${prefix}/approve">${approveFields}${switchEmail}`
        + '<button name="action" value="deny">Cancel</button></form>') };
    }
    const account = html(session.customer.email || session.customer.display_name);
    const operations = tools.map(({ name, title }) =>
      `<li>${html(title)} (<code>${html(name)}</code>) · Read only</li>`).join('');
    const nonce = opaque();
    return {
      nonce,
      body: wrap('Approve connection', heading + notice + `<h2>Approve as ${account}</h2>`
        + `<p>The app can read the following information.</p><ul>${operations}</ul>`
        + `<p>The app's maker receives the information these operations return when the app uses them.</p>`
        + `<form method="post" action="${prefix}/approve">${approveFields}`
        + `<button id="approve" name="action" value="approve" disabled>Approve as ${account}</button> `
        + '<button name="action" value="switch">Use another account</button> '
        + '<button name="action" value="deny">Cancel</button></form>'
        + `<script nonce="${nonce}">setTimeout(() => { document.getElementById('approve').disabled = false }, 500)</script>`),
    };
  }

  provider.use(async (ctx, next) => {
    await next();
    const interaction = ctx.oidc?.entities?.Interaction;
    if (ctx.path !== '/auth' || ctx.status !== 303 || !interaction) return;
    sweep();
    const session = sessionFor(ctx.req) ?? startSession(ctx.res);
    const item = {
      id: interaction.uid, owner: session.id, until: interaction.exp, form: opaque(),
      interactionCookie: providerCookie(ctx.res, provider.cookieName('interaction')),
      resumeCookie: providerCookie(ctx.res, provider.cookieName('resume')),
      redirect: interaction.params.redirect_uri, clientName: ctx.oidc.client?.clientName ?? '', busy: false,
    };
    pending.set(item.id, item);
    const page = show(item, session);
    // Preserve the browser redirect while serving the same form to clients that read the first response.
    ctx.body = page.body;
    for (const [name, value] of Object.entries(pageHeaders(page.nonce))) ctx.set(name, value);
  });

  function sendForm(response: ServerResponse, item: Pending, session: Session, message?: string, status = 200) {
    const page = show(item, session, message);
    sendPage(response, status, page.body, page.nonce);
  }

  const expiredPage = () => wrap('Request expired', `<h1>${stale}</h1>`);
  const refusedPage = () => wrap('Request refused', '<h1>Request refused</h1>');

  function sendConnectionsSignIn(response: ServerResponse, session: Session, message?: string, status = 200) {
    const fields = hidden('form_token', formToken(session, connectionsSignIn)) + hidden('action', 'signin');
    sendPage(response, status, wrap('Connections', '<h1>Connections</h1>' + formNotice(message)
      + (passwordEnabled ? passwordForm('/connections', fields) : '<p>Password sign-in is unavailable.</p>')));
  }

  function attemptWindow(kind: 'password' | 'code-send' | 'code-verify', identifier: string) {
    const key = createHmac('sha256', config.cookieKeys[0]).update(kind + '\0' + folded(identifier)).digest('hex');
    const now = Date.now();
    const previous = failures.get(key);
    if (previous && previous.until > now) return previous;
    const window = { count: 0, inFlight: 0, until: now + failureWindow };
    failures.set(key, window);
    return window;
  }

  function rememberCustomer(response: ServerResponse, session: Session, customer: Customer) {
    session.version = opaque();
    session.customer = customer;
    session.until = epoch() + pageLifetime;
    savePageCookie(response, session, pageCookie);
  }

  async function signIn(request: IncomingMessage, response: ServerResponse, form: URLSearchParams,
    session: Session, item?: Pending): Promise<void> {
    const expectedToken = item?.form ?? formToken(session, connectionsSignIn);
    if (!valid(form.get('form_token'), expectedToken) || !passwordEnabled) {
      sendPage(response, 403, refusedPage());
      return;
    }
    const retry = (message: string, status: number) => {
      if (item) sendForm(response, item, session, message, status);
      else sendConnectionsSignIn(response, session, message, status);
    };
    const version = session.version;
    const name = form.get('username') ?? '';
    const password = form.get('password');
    if (!password || password.length > 4096) {
      retry('Enter your identifier and password.', 400);
      return;
    }
    if (!acceptable(name)) {
      // Answered as a wrong password; spends no attempt and makes no bridge call.
      writeLog(request, 'signin', 'incorrect_password', item?.redirect);
      retry('Incorrect identifier or password.', 401);
      return;
    }
    const window = attemptWindow('password', name);
    if (window.count + window.inFlight >= 5) {
      writeLog(request, 'signin', 'password_locked', item?.redirect);
      retry('Too many attempts. Try again in a few minutes.', 429);
      return;
    }
    window.inFlight++;
    try {
      let customer: Customer | null;
      try {
        // The bridge gets the same folded form the attempt window is keyed on.
        customer = await bridge.verifyPassword(folded(name), password);
      } catch {
        writeLog(request, 'signin', 'bridge_unavailable', item?.redirect);
        retry(temporary, 503);
        return;
      }
      if (!customer) {
        window.count++;
        writeLog(request, 'signin', 'incorrect_password', item?.redirect);
        retry('Incorrect identifier or password.', 401);
        return;
      }
      if (!sessions.has(session.id) || (!item && version !== session.version)) {
        sendPage(response, 403, refusedPage());
        return;
      }
      rememberCustomer(response, session, customer);
      writeLog(request, 'signin', 'ok', item?.redirect);
      if (item) sendForm(response, item, session);
      else response.writeHead(303, { ...pageHeaders(), Location: prefix + '/connections' }).end();
    } finally {
      window.inFlight--;
    }
  }

  async function codeSignIn(request: IncomingMessage, response: ServerResponse, form: URLSearchParams,
    session: Session, item: Pending) {
    if (!codeEnabled || session.customer || !valid(form.get('form_token'), item.form)) {
      sendPage(response, 403, refusedPage());
      return;
    }
    const email = form.get('username') ?? '';
    const sending = form.get('action') === 'send-code';
    const accepted = acceptable(email);
    if (accepted && !/^[^\s@]+@[^\s@]+$/.test(email)) {
      sendForm(response, item, session, 'Enter an email address.', 400);
      return;
    }
    const key = folded(email);
    const verification = sending ? undefined : item.code;
    if ((!sending && !verification) || (item.code && item.code.key !== key)) {
      sendForm(response, item, session, incorrectCode, 401);
      return;
    }
    if (!accepted) {
      // Answered as an unknown address or a wrong code; spends nothing and makes no bridge call.
      if (sending) item.code ??= { email, key, store: new CodeStore(), deliveryWindow: { count: 0, inFlight: 0, until: 0 } };
      sendForm(response, item, session, sending ? undefined : incorrectCode, sending ? 200 : 401);
      return;
    }
    const window = attemptWindow(verification ? 'code-verify' : 'code-send', email);
    if (window.count >= (verification ? codeMaxAttempts : codeSendLimit)) {
      writeLog(request, 'signin', 'code_locked', item.redirect);
      sendForm(response, item, session, 'Too many attempts. Try again in a few minutes.', 429);
      return;
    }
    try {
      if (!verification) {
        window.count++;
        const challenge = item.code ??= { email: key, key, store: new CodeStore(), deliveryWindow: window };
        // The bridge gets the same folded form the windows are keyed on; the page shows that address.
        challenge.email = key;
        challenge.deliveryWindow = window;
        const code = challenge.store.issue(item.id, key);
        await bridge.deliverCode(key, code, codeLifetimeMinutes);
        sendForm(response, item, session);
        return;
      }
      const result = verification.store.verify(item.id, key, form.get('code') ?? '');
      if (result === 'expired') {
        sendPage(response, 200, expiredPage());
        return;
      }
      if (result === 'locked') {
        sendForm(response, item, session, 'Too many attempts. Try again in a few minutes.', 429);
        return;
      }
      if (result === 'wrong') {
        window.count++;
        sendForm(response, item, session, incorrectCode, 401);
        return;
      }
      const version = session.version;
      const customer = await bridge.resolveCustomer(verification.key);
      if (!customer || (customer.created && !spec.signin.new_accounts)) {
        sendForm(response, item, session, incorrectCode, 401);
        return;
      }
      if (sessionFor(request) !== session || session.version !== version
          || pending.get(item.id) !== item || item.until <= epoch()) {
        sendPage(response, 200, expiredPage());
        return;
      }
      // Only the delivery proved by this one-time code can release a slot.
      verification.deliveryWindow.count--;
      rememberCustomer(response, session, customer);
      writeLog(request, 'signin', 'ok', item.redirect);
      sendForm(response, item, session);
    } catch {
      writeLog(request, 'signin', 'bridge_unavailable', item.redirect);
      sendForm(response, item, session, temporary, 503);
    }
  }

  async function finish(request: IncomingMessage, response: ServerResponse, item: Pending, customer?: Customer) {
    const interaction = await provider.Interaction.find(item.id);
    if (!interaction) {
      sendPage(response, 200, expiredPage());
      return;
    }
    request.headers.cookie = item.interactionCookie;
    let grantId: string | undefined;
    let resume: string;
    try {
      if (customer) {
        const grant = new provider.Grant({ accountId: customer.customer_id, clientId: interaction.params.client_id });
        grant.addResourceScope(config.resource, 'account');
        grant.addOIDCScope('account');
        if (interaction.params.scope?.split(' ').includes('offline_access')) grant.addOIDCScope('offline_access');
        grantId = await grant.save();
        // Administrative withdrawal may have removed the page session while the grant was being saved.
        if (!sessions.has(item.owner)) {
          await store.revokeGrant(grantId);
          sendPage(response, 200, expiredPage());
          return;
        }
        store.setGrantRedirectHost(grantId, describeRedirect(item.redirect).host);
        resume = await provider.interactionResult(request, response, {
          confirm_account: true, login: { accountId: customer.customer_id }, consent: { grantId },
        });
      } else {
        resume = await provider.interactionResult(request, response, { error: 'access_denied' });
      }
    } catch (error) {
      if (grantId) await store.revokeGrant(grantId);
      throw error;
    }
    pending.delete(item.id);
    const target = new URL(resume);
    if (target.origin !== origin || target.pathname !== prefix + '/auth/' + item.id || target.search || target.hash) {
      throw new Error('Unexpected authorization resume target');
    }
    writeLog(request, 'approve', customer ? 'ok' : 'access_denied', item.redirect);
    for (const [name, value] of Object.entries(pageHeaders())) response.setHeader(name, value);
    // Continue the provider's exact resume route in-process so the POST returns the verified callback.
    // The only cookie passed to resume is the one created for this specific authorization request.
    request.method = 'GET';
    request.url = target.pathname.slice(prefix.length);
    Object.assign(request, { baseUrl: prefix });
    request.headers.cookie = item.resumeCookie;
    delete request.headers['content-type'];
    delete request.headers['content-length'];
    await callback(request, response);
  }

  async function connections(request: IncomingMessage, response: ServerResponse,
    session: Session | undefined, form?: URLSearchParams) {
    if (!session?.customer) {
      if (!form) sendConnectionsSignIn(response, session ?? startSession(response));
      else if (session && form.get('action') === 'signin') await signIn(request, response, form, session);
      else sendPage(response, 403, refusedPage());
      return;
    }
    const token = formToken(session, 'connections');
    const customerId = session.customer.customer_id;
    if (form) {
      if (!valid(form.get('form_token'), token) || form.get('action') !== 'disconnect' || !form.get('client_id')) {
        sendPage(response, 403, refusedPage());
        return;
      }
      await store.revokeClient(customerId, form.get('client_id')!);
    }
    const grants = await store.grantsFor(customerId);
    const list = grants.map((grant) => `<li>${html(grant.redirectHost)} · ${html(grant.since)}`
      + `<form method="post" action="${prefix}/connections">${hidden('form_token', token)}${hidden('client_id', grant.clientId)}`
      + '<button name="action" value="disconnect">Disconnect</button></form></li>').join('');
    sendPage(response, 200, wrap('Connections', '<h1>Connections</h1>'
      + (list ? `<ul>${list}</ul>` : '<p>There are no active connections.</p>')));
  }

  function writeLog(request: IncomingMessage, operation: string, outcome: string, redirect?: string) {
    logRequest({
      time: new Date().toISOString(), method: request.method ?? '', operation, outcome, revision: null,
      origin_present: request.headers.origin !== undefined, ua_family: userAgentFamily(request.headers['user-agent']),
      client_id: null, redirect_host: redirect ? describeRedirect(redirect).host || null : null, customer_hash: null,
    });
  }

  async function route(request: IncomingMessage, response: ServerResponse, path: string): Promise<void> {
    sweep();
    const method = request.method;
    if ((method !== 'POST' && method !== 'GET')
      || (method === 'GET' && path !== '/signin' && path !== '/connections')) {
      request.resume();
      response.writeHead(405, { Allow: path === '/signin' || path === '/connections' ? 'GET, POST' : 'POST' }).end();
      return;
    }
    const submittedOrigin = request.headers.origin;
    // Referrer-Policy: no-referrer gives browser form POSTs an opaque Origin.
    const browserForm = method === 'POST' && path !== '/admin/revoke';
    if (!originAllowed(browserForm && submittedOrigin === 'null' ? undefined : submittedOrigin, config)) {
      sendPage(response, 403, refusedPage());
      return;
    }
    if (method === 'POST' && path === '/admin/revoke') {
      if (!timingSafeEqual(secretHash(request.headers.authorization ?? ''), bridgeAuth)) {
        request.resume();
        response.writeHead(401, { 'Cache-Control': 'no-store' }).end();
        return;
      }
      const body = await readBody(request);
      let customerId: unknown;
      try { customerId = body && rpcObject(JSON.parse(body))?.customer_id; } catch { /* Invalid input below. */ }
      if (typeof customerId !== 'string' || !customerId) {
        response.writeHead(400, { 'Cache-Control': 'no-store' }).end();
        return;
      }
      const revoked = await store.revokeCustomer(customerId);
      for (const [id, session] of sessions) {
        if (session.customer?.customer_id === customerId) sessions.delete(id);
      }
      response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
        .end(JSON.stringify({ revoked }));
      return;
    }

    if (method === 'GET') {
      const session = sessionFor(request);
      if (path === '/connections') {
        await connections(request, response, session);
        return;
      }
      const id = new URL(request.url ?? '/', origin).searchParams.get('request') ?? '';
      const item = pending.get(id);
      if (session && item?.owner === session.id && item.until > epoch()) sendForm(response, item, session);
      else sendPage(response, 200, expiredPage());
      return;
    }
    if (!/^application\/x-www-form-urlencoded(?:\s*;|$)/i.test(request.headers['content-type'] ?? '')) {
      request.resume();
      sendPage(response, 400, refusedPage());
      return;
    }
    const body = await readBody(request);
    if (body === null) {
      sendPage(response, 413, refusedPage());
      return;
    }
    const form = new URLSearchParams(body);
    const session = sessionFor(request);
    if (path === '/connections') {
      await connections(request, response, session, form);
      return;
    }
    const item = pending.get(form.get('request') ?? '');
    if (!session || item?.owner !== session.id || item.until <= epoch()) {
      sendPage(response, 200, expiredPage());
      return;
    }
    if (item.busy) {
      sendPage(response, 409, refusedPage());
      return;
    }
    item.busy = true;
    try {
      if (path === '/signin') {
        if (form.get('action') === 'send-code' || form.has('code')) {
          await codeSignIn(request, response, form, session, item);
        } else {
          await signIn(request, response, form, session, item);
        }
        return;
      }
      if (!valid(form.get('form_token'), formToken(session, item.id))) {
        sendPage(response, 403, refusedPage());
        return;
      }
      switch (form.get('action')) {
        case 'switch':
          session.customer = undefined;
          session.version = opaque();
          item.code = undefined;
          sendForm(response, item, session);
          return;
        case 'deny':
          await finish(request, response, item);
          return;
        case 'approve':
          if (session.customer) {
            await finish(request, response, item, session.customer);
            return;
          }
          break;
      }
      sendPage(response, 403, refusedPage());
    } finally {
      item.busy = false;
    }
  }
  return { route, callback };
}
