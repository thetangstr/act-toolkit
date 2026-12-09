import type { BridgeSpec, Config } from './config.ts';

export const resourceMetadataPath = '/.well-known/oauth-protected-resource';

export function rpcObject(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined;
}

export function calledTool(body: unknown): string | undefined {
  const request = rpcObject(body);
  const name = rpcObject(request?.params)?.name;
  return request?.method === 'tools/call' && typeof name === 'string' ? name : undefined;
}

export function callsProtectedTool(body: unknown, spec: BridgeSpec, extra: ReadonlySet<string> = new Set()): boolean {
  if (Array.isArray(body)) return body.some((entry) => !Array.isArray(entry) && callsProtectedTool(entry, spec, extra));
  const name = calledTool(body);
  return name === 'get_my_account' || (name !== undefined && extra.has(name))
    || (name === 'get_capabilities' && !spec.open_operation)
    || spec.operations.some((operation) => operation.name === name);
}

export function bearerChallenge(config: Config, error?: { code: 'invalid_token'; description: string }): string {
  const quote = (value: string) => '"' + value.replace(/[\r\n]/g, ' ').replace(/["\\]/g, '\\$&') + '"';
  const fields = error ? [`error=${quote(error.code)}`, `error_description=${quote(error.description)}`] : [];
  fields.push(`resource_metadata=${quote(config.publicUrl + resourceMetadataPath + '/mcp')}`, 'scope="account"');
  return `Bearer ${fields.join(', ')}`;
}

export function isChatGptClient(userAgent: string | undefined): boolean {
  return /^openai-mcp\//.test(userAgent ?? '');
}

export function originAllowed(origin: string | undefined, config: Config): boolean {
  return origin === undefined || origin === new URL(config.publicUrl).origin;
}

const minute = 60_000;

export class Limiter {
  private readonly windows = new Map<string, { count: number; until: number }>();
  private nextSweep = 0;

  check(key: string, limitPerMinute: number, now = performance.now()):
    { ok: true } | { ok: false; retryAfter: number } {
    if (now >= this.nextSweep) this.sweep(now);
    const window = this.windows.get(key);
    if (!window || now >= window.until) {
      this.windows.set(key, { count: 1, until: now + minute });
      return { ok: true };
    }
    if (window.count >= limitPerMinute) {
      return { ok: false, retryAfter: Math.ceil((window.until - now) / 1000) };
    }
    window.count++;
    return { ok: true };
  }

  sweep(now = performance.now()): void {
    for (const [key, window] of this.windows) {
      if (now >= window.until) this.windows.delete(key);
    }
    this.nextSweep = now + minute;
  }
}
