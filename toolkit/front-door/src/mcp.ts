import { createHmac } from 'node:crypto';
import {
  createMcpHandler, DEFAULT_MAX_REQUEST_BODY_SIZE, isJsonContentType, McpServer, ProtocolError, ProtocolErrorCode,
} from '@modelcontextprotocol/server';
import type { AuthInfo, CallToolResult } from '@modelcontextprotocol/server';
import type { BridgeClient } from './bridge.ts';
import type { BridgeSpec, Config } from './config.ts';
import { deskCatalogue, deskRefKey, forwardToDesk, openDeskTools } from './desks.ts';
import { bearerChallenge, calledTool, callsProtectedTool, isChatGptClient, Limiter, originAllowed, rpcObject } from './gate.ts';
import { logRequest } from './log.ts';
import type { FileStore } from './store.ts';

export type Grant = { customerId: string; clientId: string; redirectHost: string };
export type TokenLookup = (bearer: string) => Promise<Grant | null | 'unavailable'>;

export function storeTokenLookup(store: FileStore, resource: string): TokenLookup {
  return (bearer) => store.lookupAccessToken(bearer, resource);
}

type Dependencies = { config: Config; spec: BridgeSpec; bridge: BridgeClient; lookup: TokenLookup };
type Peer = { ip: string };

const account = 'get_my_account';
const capabilities = 'get_capabilities';
const accountPath = '/agent-bridge/customers/{customer_id}/account';
const signIn = { code: 'invalid_token', description: 'Sign in to use this tool.' } as const;
const invalidToken = { code: 'invalid_token', description: 'The access token is invalid or expired.' } as const;

export function userAgentFamily(userAgent: string | undefined): string {
  if (isChatGptClient(userAgent)) return 'openai-mcp';
  const name = /^(claude|gemini|muse|mozilla)\//i.exec(userAgent ?? '')?.[1]?.toLowerCase();
  return name === 'mozilla' ? 'browser' : name ?? 'other';
}

function rpcError(status: number, code: number, message: string, body?: unknown, headers?: HeadersInit): Response {
  const id = rpcObject(body)?.id;
  return Response.json({
    jsonrpc: '2.0',
    id: typeof id === 'string' || typeof id === 'number' ? id : null,
    error: { code, message },
  }, { status, headers });
}

async function readPost(request: Request): Promise<unknown> {
  if (!isJsonContentType(request.headers.get('content-type'))) {
    return rpcError(415, -32000, 'Content-Type must be application/json.');
  }
  if (Number(request.headers.get('content-length')) > DEFAULT_MAX_REQUEST_BODY_SIZE) {
    return rpcError(413, -32000, 'Request body is too large.');
  }
  const reader = request.body?.getReader();
  if (!reader) return rpcError(400, -32700, 'Invalid JSON.');
  const decoder = new TextDecoder();
  let bytes = 0;
  let text = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > DEFAULT_MAX_REQUEST_BODY_SIZE) return rpcError(413, -32000, 'Request body is too large.');
      text += decoder.decode(value, { stream: true });
    }
    return JSON.parse(text + decoder.decode()) as unknown;
  } catch {
    return rpcError(400, -32700, 'Invalid JSON.');
  } finally {
    reader.releaseLock();
  }
}

function textResult(text: string, data: Record<string, unknown>): CallToolResult {
  return { content: [{ type: 'text', text }], structuredContent: data };
}

function toolError(text: string): CallToolResult {
  return { isError: true, content: [{ type: 'text', text }] };
}

export function operationsFor(spec: BridgeSpec) {
  return [
    { name: capabilities, title: 'Connection capabilities', description: 'See what this connection can do and which tools need sign-in.', path: null },
    { name: account, title: 'My account', description: 'Show the signed-in customer’s account and where to manage connections.', path: accountPath },
    ...spec.operations,
  ];
}

export function createMcp({ config, spec, bridge, lookup }: Dependencies):
  (req: Request, peer: Peer) => Promise<Response> {
  const limiter = new Limiter();
  const tools = operationsFor(spec);
  const byName = new Map(tools.map((tool) => [tool.name, tool]));
  const desks = config.desks;
  const deskTools = desks ? deskCatalogue(desks) : [];
  const forwarded = new Set(deskTools.map((tool) => tool.name));
  const clash = [...forwarded].find((name) => byName.has(name));
  if (clash) throw new Error(`Bridge operation ${clash} has the name of a desk tool`);
  const refKey = desks ? deskRefKey(config.dataDir) : null;
  const names = [...tools, ...deskTools].map((tool) => tool.name);
  const needsSignIn = (name: string) => forwarded.has(name) ? !openDeskTools.has(name)
    : name !== capabilities || !spec.open_operation;
  const protectedDeskTools = new Set([...forwarded].filter(needsSignIn));
  const signInScheme = { type: 'oauth2', scopes: ['account'] };
  const catalogue = [
    ...tools.map(({ name, title, description }) => ({
      name, title, description,
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
      inputSchema: { type: 'object' as const, properties: {} },
    })),
    ...deskTools,
  ].map((tool) => {
    const securitySchemes = needsSignIn(tool.name) ? [signInScheme]
      : forwarded.has(tool.name) ? [{ type: 'noauth' }, signInScheme] : [{ type: 'noauth' }];
    return { ...tool, securitySchemes, _meta: { securitySchemes } };
  });
  const statement = {
    business: spec.business.name, tools: names, needs_sign_in: names.filter(needsSignIn),
    will_not_do: [...(desks ? [] : ['Change business records']), ...spec.not_built.map(({ action }) => action)],
    limits: spec.limits, host: new URL(config.resource).host,
  };
  const instructions = [
    'This connection uses sign-in.',
    spec.open_operation ? 'get_capabilities is open.' : 'get_capabilities requires sign-in.',
    'If the connection is connected, it is already signed in.',
    spec.signin.new_accounts ? 'Signing in can create an account.' : 'Signing in requires an existing account.',
  ].join(' ');
  const signedInLine = 'This connection is signed in; get_my_account shows which account.';
  const connections = config.publicUrl + '/connections';
  const signInChallenge = bearerChallenge(config, signIn);

  const handler = createMcpHandler(({ authInfo }) => {
    const server = new McpServer({ name: spec.business.name, version: '1.0.0' }, {
      instructions, capabilities: { tools: { listChanged: false } },
    });
    const customer = authInfo?.extra?.customerId;
    // The high-level catalogue drops top-level extension fields such as securitySchemes.
    server.server.setRequestHandler('tools/list', () => ({ tools: catalogue }));
    server.server.setRequestHandler('tools/call', async ({ params }) => {
      const tool = byName.get(params.name);
      if (!tool && !forwarded.has(params.name)) throw new ProtocolError(ProtocolErrorCode.InvalidParams, 'Unknown tool.');
      if (typeof customer !== 'string' && needsSignIn(params.name)) {
        return {
          ...toolError(signIn.description),
          _meta: { 'mcp/www_authenticate': [signInChallenge] },
        };
      }
      if (!tool) {
        return forwardToDesk(desks!, refKey!, params.name, params.arguments, params._meta,
          typeof customer === 'string' ? customer : undefined);
      }
      if (tool.path === null) {
        const text = [
          `${statement.business} tools: ${statement.tools.join(', ')}.`,
          `Sign-in required: ${statement.needs_sign_in.join(', ')}.`,
          `Excluded actions: ${statement.will_not_do.join(', ')}.`,
          `Calls per minute: ${statement.limits.signed} signed in, ${statement.limits.unsigned} unsigned.`,
          `Host: ${statement.host}.`,
          ...(customer ? [signedInLine] : []),
        ].join('\n');
        return textResult(text, customer ? { ...statement, sign_in: signedInLine } : statement);
      }
      if (typeof customer !== 'string') return toolError(signIn.description);
      try {
        const read = await bridge.read(tool.path, customer);
        if (!read) return toolError('The requested information is unavailable.');
        return tool.name === account
          ? textResult(`${read.text}\nManage your connections: ${connections}`, { ...read.data, connections })
          : textResult(read.text, read.data);
      } catch {
        return toolError('The business is temporarily unavailable. Please try again later.');
      }
    });
    return server;
  }, { legacy: 'stateless' });

  return async (req, peer) => {
    const origin = req.headers.get('origin') ?? undefined;
    const userAgent = req.headers.get('user-agent') ?? undefined;
    let body: unknown;
    let grant: Grant | null = null;
    let outcome = 'internal_error';
    try {
      if (!originAllowed(origin, config)) {
        outcome = 'origin_forbidden';
        return rpcError(403, -32000, 'Origin is forbidden.');
      }
      if (req.method === 'POST') {
        body = await readPost(req);
        if (body instanceof Response) {
          outcome = 'invalid_request';
          return body;
        }
      }

      const authorization = req.headers.get('authorization');
      let authInfo: AuthInfo | undefined;
      if (authorization !== null) {
        const bearer = /^Bearer +([A-Za-z0-9._~+/\-]+=*)$/i.exec(authorization)?.[1];
        let result: Awaited<ReturnType<TokenLookup>> = null;
        try {
          if (bearer) result = await lookup(bearer);
        } catch {
          result = 'unavailable';
        }
        if (result === 'unavailable') {
          outcome = 'lookup_unavailable';
          return rpcError(503, -32000, 'Sign-in is temporarily unavailable.', body, { 'retry-after': '5' });
        }
        if (!bearer || !result) {
          outcome = 'invalid_token';
          return rpcError(401, -32000, invalidToken.description, body,
            { 'www-authenticate': bearerChallenge(config, invalidToken) });
        }
        grant = result;
        authInfo = { token: bearer, clientId: grant.clientId, scopes: ['account'],
          extra: { customerId: grant.customerId } };
      }

      const key = grant ? `customer:${grant.customerId}` : `peer:${peer.ip}`;
      const limit = grant ? spec.limits.signed : spec.limits.unsigned;
      const count = Array.isArray(body) ? body.length || 1 : 1;
      const now = performance.now();
      for (let index = 0; index < count; index++) {
        const quota = limiter.check(key, limit, now);
        if (!quota.ok) {
          outcome = 'rate_limited';
          return rpcError(429, -32000, 'Too many requests.', body, { 'retry-after': String(quota.retryAfter) });
        }
      }
      if (!grant && callsProtectedTool(body, spec, protectedDeskTools) && !(config.chatgptResultChallenge && isChatGptClient(userAgent))) {
        outcome = 'sign_in_required';
        return rpcError(401, -32000, signIn.description, body, { 'www-authenticate': signInChallenge });
      }
      const response = await handler.fetch(req, { parsedBody: body, authInfo });
      outcome = `http_${response.status}`;
      return response;
    } catch {
      return rpcError(500, -32603, 'Internal server error.', body);
    } finally {
      const request = rpcObject(body);
      const params = rpcObject(request?.params);
      const revision = req.headers.get('mcp-protocol-version') ?? params?.protocolVersion
        ?? rpcObject(params?._meta)?.['io.modelcontextprotocol/protocolVersion'];
      const name = calledTool(body);
      const method = request?.method;
      const operation = name && (byName.has(name) || forwarded.has(name)) ? name
        : typeof method === 'string' && ['initialize', 'notifications/initialized', 'server/discover', 'tools/list'].includes(method)
          ? method : null;
      logRequest({
        time: new Date().toISOString(),
        method: req.method,
        operation,
        outcome,
        revision: typeof revision === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(revision) ? revision : null,
        origin_present: origin !== undefined,
        ua_family: userAgentFamily(userAgent),
        client_id: grant?.clientId ?? null,
        redirect_host: grant?.redirectHost ?? null,
        customer_hash: grant ? createHmac('sha256', config.cookieKeys[0]).update(grant.customerId).digest('hex') : null,
      });
    }
  };
}
