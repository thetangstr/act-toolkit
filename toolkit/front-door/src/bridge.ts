export type Customer = { customer_id: string; display_name: string; email: string };
export type ReadResult = { text: string; data: Record<string, unknown> };

export class BridgeUnavailable extends Error {}

export const customerReadPath = /^\/agent-bridge\/customers\/\{customer_id\}\/([a-zA-Z0-9_-]+)$/;

export function loopbackBridgeUrl(value: string): URL {
  const url = new URL(value);
  if (!/^https?:\/\/127\.0\.0\.1(?::[0-9]+)?\/?$/.test(value) || url.hostname !== '127.0.0.1') {
    throw new Error('Expected a loopback bridge origin');
  }
  return url;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0;
}

function isCustomer(value: unknown): value is Customer & Record<string, unknown> {
  return isPlainObject(value) && isNonEmptyString(value.customer_id)
    && isNonEmptyString(value.display_name) && isNonEmptyString(value.email);
}

function isResolvedCustomer(value: unknown): value is Customer & { created: boolean } {
  return isCustomer(value) && typeof value.created === 'boolean';
}

function isReadResult(value: unknown): value is ReadResult {
  return isPlainObject(value) && isNonEmptyString(value.text) && isPlainObject(value.data);
}

export class BridgeClient {
  private readonly origin: URL;
  private readonly secret: string;
  private readonly timeoutMs: number;

  constructor(url: string, secret: string, timeoutMs = 5000) {
    this.origin = loopbackBridgeUrl(url);
    this.secret = secret;
    this.timeoutMs = timeoutMs;
  }

  async version(): Promise<{ bridge_version: number; calls: string[] }> {
    const result = await this.request<{ bridge_version: number; calls: string[] }>('version');
    if (typeof result?.bridge_version !== 'number' || !Array.isArray(result.calls)
        || !result.calls.every((call) => typeof call === 'string')) {
      throw new BridgeUnavailable('Bridge returned an invalid version response');
    }
    return result;
  }

  verifyPassword(identifier: string, password: string): Promise<Customer | null> {
    return this.request<Customer | null>('verify-password', { identifier, password }, 401, isCustomer);
  }

  deliverCode(email: string, code: string, expiresInMinutes: number): Promise<void> {
    return this.request<void>('deliver-code', { email, code, expires_in_minutes: expiresInMinutes });
  }

  resolveCustomer(email: string): Promise<(Customer & { created: boolean }) | null> {
    return this.request<(Customer & { created: boolean }) | null>(
      'resolve-customer', { email }, 404, isResolvedCustomer);
  }

  read(path: string, customerId: string): Promise<ReadResult | null> {
    const match = customerReadPath.exec(path);
    if (!match || !customerId || customerId === '.' || customerId === '..') {
      return Promise.reject(new Error('Invalid bridge read path or customer id'));
    }
    return this.request<ReadResult | null>(
      `customers/${encodeURIComponent(customerId)}/${match[1]}`, undefined, 404, isReadResult);
  }

  private async request<T>(
    path: string,
    payload?: Record<string, unknown>,
    absentStatus?: number,
    validate?: (body: unknown) => body is T,
  ): Promise<T> {
    const headers = new Headers({ authorization: `Bearer ${this.secret}` });
    if (payload) headers.set('content-type', 'application/json');
    try {
      const response = await fetch(new URL(`/agent-bridge/${path}`, this.origin), {
        method: payload ? 'POST' : 'GET',
        headers,
        body: payload ? JSON.stringify(payload) : undefined,
        signal: AbortSignal.timeout(this.timeoutMs),
        redirect: 'error',
      });
      if (response.status === absentStatus) {
        await response.body?.cancel();
        return null as T;
      }
      const expected = path === 'deliver-code' ? 202 : 200;
      if (response.status !== expected) {
        await response.body?.cancel();
        throw new BridgeUnavailable(`Bridge returned HTTP ${response.status}`);
      }
      if (expected === 202) {
        await response.body?.cancel();
        return undefined as T;
      }
      const body: unknown = await response.json();
      if (validate && !validate(body)) {
        throw new BridgeUnavailable('Bridge returned an invalid response body');
      }
      return body as T;
    } catch (error) {
      if (error instanceof BridgeUnavailable) throw error;
      throw new BridgeUnavailable('Bridge request failed');
    }
  }
}
