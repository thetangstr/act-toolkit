import { once } from 'node:events';
import { readFileSync } from 'node:fs';
import { createServer as httpServer } from 'node:http';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { createServer as httpsServer } from 'node:https';
import { isIP } from 'node:net';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import type { ReadableStream as NodeWebReadableStream } from 'node:stream/web';
import { createProvider } from './authz.ts';
import { BridgeClient, customerReadPath } from './bridge.ts';
import { loadBridgeSpec } from './config.ts';
import type { Config } from './config.ts';
import { originAllowed, resourceMetadataPath } from './gate.ts';
import { logRequest } from './log.ts';
import { createMcp, storeTokenLookup, userAgentFamily } from './mcp.ts';
import type { TokenLookup } from './mcp.ts';
import { createPages } from './pages.ts';
import { FileStore } from './store.ts';
import { benchMarker, benchMarkerPath, protectedResourceMetadata, setupPage } from './metadata.ts';

export async function startFrontDoor(config: Config, lookup?: TokenLookup):
  Promise<{ url: string; close(): Promise<void> }> {
  const spec = loadBridgeSpec(config.bridgeSpecPath);
  const bridge = new BridgeClient(config.bridgeUrl, config.bridgeSecret);
  const version = await bridge.version();
  if (version.bridge_version !== spec.bridge_version) {
    throw new Error(`Bridge version must be ${spec.bridge_version}`);
  }

  const required = new Set(Object.keys(spec.calls).map((name) => name.replaceAll('_', '-')));
  for (const operation of spec.operations) {
    const [, name] = customerReadPath.exec(operation.path)!;
    required.add(name);
  }
  const advertised = new Set(version.calls);
  const missing = [...required].filter((call) => !advertised.has(call));
  if (missing.length) throw new Error(`Bridge is missing required calls: ${missing.join(', ')}`);

  const steps = JSON.parse(readFileSync(new URL('../../knowledge/setup-steps.json', import.meta.url), 'utf8'));
  const page = setupPage(config, spec, steps);
  const metadata = protectedResourceMetadata(config, spec);
  const marker = benchMarker(config);
  const store = new FileStore(config.dataDir);
  const provider = createProvider({ config, spec, store });
  const auth = createPages({ config, spec, bridge, provider, store });
  const mcp = createMcp({ config, spec, bridge, lookup: lookup ?? storeTokenLookup(store, config.resource) });
  const pagePaths = new Set(['/signin', '/approve', '/connections', '/admin/revoke']);
  const providerPaths = new Set([
    '/auth', '/token', '/reg', '/revoke', '/jwks',
    '/.well-known/oauth-authorization-server', '/.well-known/openid-configuration',
  ]);
  const issuer = new URL(config.publicUrl);
  const prefix = config.company ? '/' + config.company : '';
  const markerPath = benchMarkerPath(config.company);
  const issuerAliases = new Map([
    ['/.well-known/oauth-authorization-server' + prefix, '/.well-known/oauth-authorization-server'],
    ['/.well-known/openid-configuration' + prefix, '/.well-known/openid-configuration'],
  ]);
  const companyResourcePath = `${resourceMetadataPath}${prefix}/mcp`;

  async function serve(request: IncomingMessage, response: ServerResponse): Promise<void> {
    const method = request.method ?? '';
    const target = request.url ?? '';
    const fullPath = target.split('?', 1)[0];
    if (fullPath !== '/healthz' && config.sessionUntil !== null && Date.now() / 1000 >= config.sessionUntil) {
      request.resume();
      response.writeHead(503, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' })
        .end('Session ended. Test business. Synthetic data. Not a real company.');
      return;
    }
    const fromProxy = config.trustProxy && config.tls === null;
    const forwarded = request.headers['x-forwarded-for'];
    const peer = fromProxy && typeof forwarded === 'string' && isIP(forwarded) ? forwarded : undefined;
    if (peer) request.headers['x-forwarded-for'] = peer;
    else delete request.headers['x-forwarded-for'];
    if (!fromProxy) delete request.headers['x-forwarded-proto'];
    delete request.headers['x-forwarded-host'];
    if (fromProxy) request.headers['x-forwarded-host'] = issuer.host;

    const path = fullPath === '/healthz' ? fullPath
      : issuerAliases.get(fullPath) ?? (fullPath === prefix ? '/'
        : fullPath.startsWith(prefix + '/') ? fullPath.slice(prefix.length) : undefined);
    if (path && (pagePaths.has(path) || providerPaths.has(path)
      || path.startsWith('/auth/') || path.startsWith('/reg/'))) {
      request.headers.host = issuer.host;
      if (pagePaths.has(path)) {
        await auth.route(request, response, path);
      } else {
        if (path === '/auth' || path.startsWith('/auth/')) {
          const session = provider.cookieName('session');
          request.headers.cookie = request.headers.cookie?.split(/;\s*/).filter((cookie) => {
            const name = cookie.split('=', 1)[0];
            return name !== session && name !== session + '.sig';
          }).join('; ');
        }
        // The provider routes on the mounted request path and uses baseUrl to generate
        // its public endpoints, resume links, and cookie paths.
        Object.assign(request, { baseUrl: prefix, url: path + target.slice(fullPath.length) });
        await auth.callback(request, response);
      }
      return;
    }
    const accepts = request.headers.accept?.split(',').map((type) => type.split(';', 1)[0].trim()) ?? [];
    const browser = method === 'GET' && (path === '/' || (path === '/mcp' && accepts.includes('text/html')));
    const exchange = path === '/mcp' && !browser
      && (method === 'POST' || method === 'DELETE' || (method === 'GET' && accepts.includes('text/event-stream')));
    let reply: Response;
    if (exchange) {
      const abort = new AbortController();
      response.once('close', () => abort.abort());
      const headers = new Headers();
      for (let index = 0; index < request.rawHeaders.length; index += 2) {
        headers.append(request.rawHeaders[index], request.rawHeaders[index + 1]);
      }
      const init = {
        method, headers, signal: abort.signal,
        // Node and Fetch type the same Web Streams runtime differently.
        body: method === 'POST' ? Readable.toWeb(request) as unknown as ReadableStream<Uint8Array> : undefined,
        duplex: 'half' as const,
      };
      reply = await mcp(new Request(config.resource, init), { ip: peer ?? request.socket.remoteAddress ?? '' });
    } else {
      let operation: string | null = null;
      let outcome = 'ok';
      if (!originAllowed(request.headers.origin, config)) {
        outcome = 'origin_forbidden';
        reply = Response.json({ error: 'origin_forbidden' }, { status: 403 });
      } else if (browser) {
        operation = 'setup';
        reply = new Response(page, { headers: { 'content-type': 'text/html; charset=utf-8' } });
      } else if (method === 'GET' && (fullPath === companyResourcePath || path === resourceMetadataPath + '/mcp'
        || (!prefix && path === resourceMetadataPath))) {
        operation = 'protected_resource_metadata';
        reply = Response.json(metadata);
      } else if (method === 'GET' && fullPath === markerPath && marker) {
        operation = 'bench_marker';
        reply = Response.json(marker, { headers: { 'cache-control': 'no-store' } });
      } else if (method === 'GET' && path === '/healthz') {
        operation = 'healthz';
        reply = Response.json({ ok: true });
      } else {
        outcome = 'not_found';
        reply = Response.json({ error: 'not_found' }, { status: 404 });
      }
      logRequest({
        time: new Date().toISOString(),
        method,
        operation,
        outcome,
        revision: null,
        origin_present: request.headers.origin !== undefined,
        ua_family: userAgentFamily(request.headers['user-agent']),
        client_id: null,
        redirect_host: null,
        customer_hash: null,
      });
    }
    if (!request.readableEnded) request.resume();
    const headers = Object.fromEntries(reply.headers);
    if (prefix && headers['www-authenticate']) {
      headers['www-authenticate'] = headers['www-authenticate'].replace(
        config.publicUrl + resourceMetadataPath + '/mcp', issuer.origin + companyResourcePath,
      );
    }
    response.writeHead(reply.status, headers);
    if (reply.body) await pipeline(Readable.fromWeb(reply.body as unknown as NodeWebReadableStream<Uint8Array>), response);
    else response.end();
  }

  const handle = (request: IncomingMessage, response: ServerResponse) => {
    void serve(request, response).catch(() => {
      if (response.destroyed) return;
      if (response.headersSent) response.destroy();
      else response.writeHead(500, { 'content-type': 'application/json' }).end('{"error":"internal_error"}');
    });
  };

  const server = config.tls
    ? httpsServer({ cert: readFileSync(config.tls.certFile), key: readFileSync(config.tls.keyFile) }, handle)
    : httpServer(handle);
  server.listen(config.listenPort, '127.0.0.1');
  await once(server, 'listening');
  const address = server.address();
  if (address === null || typeof address === 'string') throw new Error('Front door has no TCP address');
  return {
    url: `${config.tls ? 'https' : 'http'}://127.0.0.1:${address.port}`,
    close: () => new Promise<void>((resolve, reject) => {
      server.close((error) => error ? reject(error) : resolve());
    }),
  };
}
