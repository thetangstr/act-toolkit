import { generateKeyPairSync } from 'node:crypto';
import { readFileSync } from 'node:fs';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { request as httpsRequest } from 'node:https';
// @ts-expect-error The pinned provider ships JavaScript only. The interfaces below describe the integration surface.
import { errors, interactionPolicy, Provider as OidcProvider } from 'oidc-provider';
import { describeRedirect, googleOnly } from './apps.ts';
import type { BridgeSpec, Config } from './config.ts';
import { logRequest } from './log.ts';
import { userAgentFamily } from './mcp.ts';
import { RecordAlreadyUsed } from './store.ts';
import type { FileStore } from './store.ts';

const metadataLimit = 64 * 1024;
const day = 86400;
const requestTtl = 600;

type Interaction = {
  uid: string;
  exp: number;
  returnTo: string;
  params: { client_id: string; redirect_uri: string; scope?: string };
};
type Client = {
  clientId: string;
  clientName?: string;
  redirectUris: string[];
  grantTypeAllowed(grant: string): boolean;
};
type Context = {
  req: IncomingMessage;
  res: ServerResponse;
  method: string;
  path: string;
  ip: string;
  status: number;
  body: unknown;
  set(name: string, value: string): void;
  oidc: { result?: { confirm_account?: boolean }; params?: Partial<Interaction['params']>; client?: Client; entities?: { Interaction?: Interaction } };
};
type Callback = (request: IncomingMessage, response: ServerResponse) => Promise<void>;
type Result = { error: 'access_denied' } | {
  confirm_account: true; login: { accountId: string }; consent: { grantId: string };
};

export type Provider = {
  callback(): Callback;
  use(middleware: (ctx: Context, next: () => Promise<void>) => Promise<void>): void;
  on(event: 'authorization.error', listener: (ctx: Context, error: { error?: string }) => void): void;
  proxy: boolean;
  maxIpsCount: number;
  silent: boolean;
  cookieName(which: 'session' | 'resume' | 'interaction'): string;
  Interaction: { find(id: string): Promise<Interaction | undefined> };
  Grant: new (data: { accountId: string; clientId: string }) => {
    addResourceScope(resource: string, scope: string): void;
    addOIDCScope(scope: string): void;
    save(): Promise<string>;
  };
  interactionResult(req: IncomingMessage, res: ServerResponse, result: Result): Promise<string>;
};

const isLoopbackDocument = (id: string) =>
  /^https:\/\/127\.0\.0\.1(?::\d+)?\//.test(id) && URL.parse(id)?.hostname === '127.0.0.1';

function benchDocument(url: URL, options: RequestInit, ca: Buffer | undefined): Promise<Response> {
  return new Promise((resolve, reject) => {
    const request = httpsRequest(url, {
      method: options.method, headers: Object.fromEntries(new Headers(options.headers)), ca,
      signal: options.signal ?? undefined, agent: false,
    }, (response) => {
      // The provider requests manual redirects. Cap the body during the read as well as after it.
      const chunks: Buffer[] = [];
      let size = 0;
      response.on('data', (chunk: Buffer) => {
        size += chunk.length;
        if (size > metadataLimit) request.destroy(new Error('Client document too large'));
        else chunks.push(chunk);
      });
      response.on('error', reject);
      response.on('end', () => {
        const status = response.statusCode ?? 502;
        resolve(new Response([204, 205, 304].includes(status) ? null : Buffer.concat(chunks), {
          status, headers: Object.entries(response.headers).flatMap(([name, value]) =>
            value === undefined ? [] : [[name, Array.isArray(value) ? value.join(', ') : value]]),
        }));
      });
    });
    request.on('error', reject);
    request.end();
  });
}

function nativeLoopback(value: unknown): boolean {
  const url = typeof value === 'string' && URL.parse(value);
  return !!url && url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname)
    && !url.username && !url.password && !url.hash;
}

function nativeHttps(value: unknown): boolean {
  const url = typeof value === 'string' && URL.parse(value);
  return !!url && url.protocol === 'https:' && !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
    && !url.username && !url.password && !url.hash;
}

export function createProvider({ config, spec, store }: { config: Config; spec: BridgeSpec; store: FileStore }): Provider {
  const dcr = config.registration !== 'cimd_only';
  const policy = interactionPolicy.base();
  policy.add(new interactionPolicy.Prompt({ name: 'confirm_account' }, new interactionPolicy.Check(
    'confirm_account', 'explicit per-request approval required', ({ oidc }: Context) => !oidc.result?.confirm_account,
  )), 0);
  const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
  const prefix = config.company ? '/' + config.company : '';
  const localDocuments = config.bench !== null && new URL(config.publicUrl).hostname === '127.0.0.1';
  const ca = localDocuments && config.tls ? readFileSync(config.tls.certFile) : undefined;

  const provider: Provider = new OidcProvider(config.publicUrl, {
    adapter: (model: string) => {
      const adapter = store.adapter(model);
      return { ...adapter, consume: async (id: string) => {
        try {
          await adapter.consume(id);
        } catch (error) {
          if (error instanceof RecordAlreadyUsed) throw new errors.InvalidGrant('authorization record already used');
          throw error;
        }
      } };
    },
    responseTypes: ['code'],
    clientAuthMethods: ['none'],
    clientDefaults: { token_endpoint_auth_method: 'none' },
    scopes: ['account', 'offline_access'],
    pkce: { required: () => true },
    allowOmittingSingleRegisteredRedirectUri: false,
    jwks: { keys: [privateKey.export({ format: 'jwk' })] },
    cookies: {
      keys: config.cookieKeys,
      short: { secure: true, signed: true, sameSite: 'lax' },
      long: { secure: true, signed: true, sameSite: 'lax', path: prefix + '/' },
    },
    interactions: { policy, url: (_ctx: Context, interaction: Interaction) => prefix + '/signin?request=' + interaction.uid },
    ttl: {
      AuthorizationCode: 60, Interaction: requestTtl, Grant: 90 * day, Session: 3600,
      AccessToken: config.bench?.accessTtl ?? 900,
      RefreshToken: (_ctx: Context, _token: unknown, client: Client) => (googleOnly(client.redirectUris) ? 90 : 30) * day,
    },
    routes: { revocation: '/revoke' },
    features: {
      devInteractions: { enabled: false },
      // Neither endpoint is routed, so neither is advertised.
      rpInitiatedLogout: { enabled: false },
      pushedAuthorizationRequests: { enabled: false },
      userinfo: { enabled: false },
      registration: { enabled: dcr, issueRegistrationAccessToken: dcr },
      registrationManagement: { enabled: dcr },
      revocation: { enabled: true, allowedPolicy: (_ctx: Context, client: Client, token: { clientId: string }) =>
        client.clientId === token.clientId },
      clientIdMetadataDocument: {
        enabled: config.registration !== 'dcr_only',
        ack: 'draft-03',
        allowFetch: (_ctx: Context, id: string) => localDocuments || !isLoopbackDocument(id),
        cacheDuration: { min: 3600, max: 3600 },
      },
      resourceIndicators: {
        enabled: true,
        useGrantedResource: () => true,
        defaultResource: (_ctx: Context, _client: Client, candidates?: string[]) => {
          if (candidates?.length === 1 && candidates[0] === config.resource) return config.resource;
          throw new errors.InvalidTarget('resource indicator required');
        },
        getResourceServerInfo: (_ctx: Context, indicator: string) => {
          if (indicator !== config.resource) throw new errors.InvalidTarget();
          return { scope: 'account', audience: config.resource, accessTokenFormat: 'opaque' };
        },
      },
    },
    fetchResponseBodyLimits: { 'client_id metadata document': metadataLimit },
    fetch: (input: string | URL, options: RequestInit & { dispatcher?: unknown }) => {
      const url = URL.parse(String(input));
      if (!url || url.protocol !== 'https:' || options.redirect !== 'manual') throw new Error('Invalid client document URL');
      if (localDocuments && isLoopbackDocument(String(input))) return benchDocument(url, options, ca);
      if (!options.dispatcher) throw new Error('Protected client document fetch unavailable');
      return fetch(url, options);
    },
    extraClientMetadata: {
      properties: ['application_type'],
      validator: (_ctx: Context, _name: string, _value: unknown, metadata: Record<string, unknown>) => {
        const redirects = metadata.redirect_uris;
        if (metadata.token_endpoint_auth_method === 'none' && Array.isArray(redirects)
          && redirects.some(nativeLoopback) && redirects.every((uri) => nativeLoopback(uri) || nativeHttps(uri))) {
          metadata.application_type = 'native';
        }
      },
    },
    issueRefreshToken: (_ctx: Context, client: Client) => client.grantTypeAllowed('refresh_token'),
    expiresWithSession: () => false,
    rotateRefreshToken: ({ oidc }: Context) => !googleOnly(oidc.client!.redirectUris),
    revokeGrantPolicy: () => true,
    findAccount: (_ctx: Context, accountId: string) => ({ accountId, claims: () => ({ sub: accountId }) }),
    renderError: (ctx: Context) => {
      ctx.set('Content-Type', 'text/html; charset=utf-8');
      ctx.set('Cache-Control', 'no-store');
      ctx.set('Referrer-Policy', 'no-referrer');
      ctx.set('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'");
      const test = config.bench || spec.business.test_business
        ? '<p>Test business. Synthetic data. Not a real company.</p>' : '';
      ctx.body = '<!doctype html><html lang="en"><meta charset="utf-8"><title>Authorization</title>'
        + '<h1>Authorization could not continue</h1><p>Start again from your assistant.</p>' + test + '</html>';
    },
  });
  provider.proxy = config.trustProxy;
  provider.maxIpsCount = 1;
  provider.silent = true;
  provider.on('authorization.error', (ctx, error) => {
    if (error.error !== 'invalid_target') return;
    const redirect = ctx.oidc.params?.redirect_uri;
    logRequest({
      time: new Date().toISOString(), method: ctx.method, operation: 'authorize', outcome: 'invalid_target',
      revision: null, origin_present: ctx.req.headers.origin !== undefined,
      ua_family: userAgentFamily(ctx.req.headers['user-agent']), client_id: ctx.oidc.client?.clientId ?? null,
      redirect_host: redirect ? describeRedirect(redirect).host || null : null, customer_hash: null,
    });
  });
  // The provider always lists `openid`, but the front door issues no ID tokens and Approve never grants it.
  // ChatGPT requests every advertised OIDC scope, and an ungranted `openid` sends Approve back to sign-in.
  provider.use(async (ctx, next) => {
    await next();
    const body = ctx.body as { scopes_supported?: unknown } | undefined;
    if (ctx.method === 'GET' && ['/.well-known/oauth-authorization-server', '/.well-known/openid-configuration']
      .includes(ctx.path) && Array.isArray(body?.scopes_supported)) {
      body.scopes_supported = body.scopes_supported.filter((scope) => scope !== 'openid');
    }
  });
  if (dcr) {
    const registrations = new Map<string, { count: number; until: number }>();
    let sweepAt = 0;
    provider.use(async (ctx, next) => {
      if (ctx.method !== 'POST' || ctx.path !== '/reg') {
        await next();
        return;
      }
      const now = Date.now();
      if (now >= sweepAt) {
        for (const [ip, window] of registrations) if (now >= window.until) registrations.delete(ip);
        sweepAt = now + 60_000;
      }
      const previous = registrations.get(ctx.ip);
      const window = previous && previous.until > now ? previous : { count: 0, until: now + 3_600_000 };
      if (window.count >= 20) {
        ctx.status = 429;
        ctx.set('Retry-After', String(Math.ceil((window.until - now) / 1000)));
        ctx.set('Cache-Control', 'no-store');
        ctx.body = { error: 'temporarily_unavailable' };
        return;
      }
      window.count++;
      registrations.set(ctx.ip, window);
      await next();
    });
  }
  return provider;
}
