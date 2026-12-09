import { readFileSync } from 'node:fs';
import { customerReadPath, loopbackBridgeUrl } from './bridge.ts';

export type Config = {
  publicUrl: string;
  company: string | null;
  listenPort: number;
  sessionUntil: number | null;
  resource: string;
  bridgeSpecPath: string;
  bridgeUrl: string;
  bridgeSecret: string;
  cookieKeys: string[];
  dataDir: string;
  registration: 'both' | 'dcr_only' | 'cimd_only';
  chatgptResultChallenge: boolean;
  trustProxy: boolean;
  tls: { certFile: string; keyFile: string } | null;
  bench: { token: string; accessTtl: number | null; sessionUntil: number | null } | null;
  desks: Map<string, Desk> | null;
};

export type Desk = { name: string; url: string; secret: string };

type CallName = 'verify_password' | 'deliver_code' | 'resolve_customer' | 'account';
type Status = 'to_add' | 'exists';
type Method = 'password' | 'email_code';
type Call = { status: Status; existing_code: string[]; note: string };
type Operation = {
  name: string;
  path: string;
  title: string;
  description: string;
  from_actions: string[];
  existing_code: string[];
  requirements?: string[];
  status: Status;
};

export type BridgeSpec = {
  bridge_version: 1;
  business: { name: string; test_business: boolean };
  implementation: 'in_app' | 'adapter';
  signin: {
    methods: Method[];
    identifier: { kind: 'email' | 'username'; label: string };
    new_accounts: boolean;
  };
  calls: Pick<Record<CallName, Call>, 'account'> & Partial<Record<Exclude<CallName, 'account'>, Call>>;
  operations: Operation[];
  open_operation: boolean;
  limits: { signed: number; unsigned: number };
  withdrawal: { revoke_on: string[] };
  not_built: { action: string; mark: 'needs_approval'; why: string }[];
  open_blocking: string[];
};

export class ConfigError extends Error {
  constructor(variable: string, detail: string) {
    super(`${variable}: ${detail}`);
    this.name = 'ConfigError';
  }
}

export class SpecError extends Error {
  constructor(field: string, detail: string) {
    super(`${field}: ${detail}`);
    this.name = 'SpecError';
  }
}

export function loadConfig(env: NodeJS.ProcessEnv): Config {
  function required(variable: string): string {
    const value = env[variable];
    if (!value?.trim()) throw new ConfigError(variable, 'required');
    return value;
  }

  function flag(variable: string): boolean {
    const value = env[variable];
    if (value === undefined || value === '0') return false;
    if (value === '1') return true;
    throw new ConfigError(variable, 'expected 0 or 1');
  }

  function positiveInteger(variable: string): number | null {
    const value = env[variable];
    if (value === undefined) return null;
    const number = Number(value);
    if (!/^[0-9]+$/.test(value) || !Number.isSafeInteger(number) || number < 1) {
      throw new ConfigError(variable, 'expected a positive integer');
    }
    return number;
  }

  const publicUrl = required('PUBLIC_URL');
  const match = /^https:\/\/[^/?#@\s\\]+(?:\/([a-z0-9][a-z0-9_-]*))?$/.exec(publicUrl);
  const url = URL.parse(publicUrl);
  const company = match?.[1] ?? null;
  if (!url || !match || url.pathname !== (company === null ? '/' : '/' + company)) {
    throw new ConfigError('PUBLIC_URL', 'expected an HTTPS address with up to one company path segment and no trailing slash');
  }
  const listenPort = env.LISTEN_PORT ?? (url.port || '443');
  if (!/^[0-9]{1,5}$/.test(listenPort) || Number(listenPort) > 65535) {
    throw new ConfigError('LISTEN_PORT', 'expected a TCP port from 0 to 65535');
  }
  const sessionUntil = positiveInteger('BENCH_SESSION_UNTIL');
  const bridgeUrl = required('BRIDGE_URL');
  try {
    loopbackBridgeUrl(bridgeUrl);
  } catch {
    throw new ConfigError('BRIDGE_URL', 'expected an HTTP or HTTPS origin on 127.0.0.1');
  }
  const cookieKeys = required('COOKIE_KEYS').split(',').map((key) => key.trim());
  if (cookieKeys.some((key) => !key)) throw new ConfigError('COOKIE_KEYS', 'expected comma-separated keys');

  const registration = env.REGISTRATION ?? 'both';
  if (registration !== 'both' && registration !== 'dcr_only' && registration !== 'cimd_only') {
    throw new ConfigError('REGISTRATION', 'expected both, dcr_only or cimd_only');
  }
  const tls = env.TLS_CERT_FILE !== undefined || env.TLS_KEY_FILE !== undefined
    ? { certFile: required('TLS_CERT_FILE'), keyFile: required('TLS_KEY_FILE') }
    : null;
  const token = env.BENCH_TOKEN === undefined ? null : required('BENCH_TOKEN');

  return {
    publicUrl,
    company,
    listenPort: Number(listenPort),
    sessionUntil,
    resource: `${publicUrl}/mcp`,
    bridgeSpecPath: required('BRIDGE_SPEC'),
    bridgeUrl,
    bridgeSecret: required('BRIDGE_SECRET'),
    cookieKeys,
    dataDir: required('DATA_DIR'),
    registration,
    chatgptResultChallenge: flag('CHATGPT_RESULT_CHALLENGE'),
    trustProxy: flag('TRUST_PROXY'),
    tls,
    bench: token === null ? null : {
      token,
      accessTtl: positiveInteger('BENCH_ACCESS_TTL'),
      sessionUntil,
    },
    desks: env.DESKS === undefined ? null : loadDesks(required('DESKS'), env),
  };
}

// The desk map file holds business IDs, names and desk origins. Secrets stay in the environment.
function loadDesks(path: string, env: NodeJS.ProcessEnv): Map<string, Desk> {
  const fail = (detail: string) => new ConfigError('DESKS', detail);
  let contents: unknown;
  try {
    contents = JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    throw fail('could not read a JSON document');
  }
  if (!contents || typeof contents !== 'object' || Array.isArray(contents) || !Object.keys(contents).length) {
    throw fail('expected an object mapping business IDs to desks');
  }
  const desks = new Map<string, Desk>();
  for (const [id, value] of Object.entries(contents)) {
    if (!/^[a-z0-9][a-z0-9_-]*$/.test(id)) throw fail(`${id}: expected a lowercase business ID`);
    const entry = value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
    const { name, url, secret_env: secretEnv, ...rest } = entry;
    if (Object.keys(rest).length) throw fail(`${id}: expected only name, url and secret_env`);
    if (typeof name !== 'string' || !name.trim()) throw fail(`${id}.name: expected a non-empty string`);
    if (typeof url !== 'string' || !URL.parse(url)
      || !/^(?:https:\/\/[^/?#@\s\\]+|http:\/\/127\.0\.0\.1(?::[0-9]+)?)$/.test(url)) {
      throw fail(`${id}.url: expected an HTTPS origin, or HTTP on 127.0.0.1, with no path`);
    }
    const secret = typeof secretEnv === 'string' ? env[secretEnv] : undefined;
    if (!secret?.trim()) throw fail(`${id}.secret_env: expected the name of a set environment variable`);
    if (!/^[\x21-\x7e]+$/.test(secret)) throw fail(`${id}.secret_env: the secret must be printable ASCII with no spaces`);
    desks.set(id, { name, url, secret });
  }
  return desks;
}

function object(value: unknown, field: string): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new SpecError(field, 'expected an object');
  }
  return value as Record<string, unknown>;
}

function keys(value: Record<string, unknown>, field: string, allowed: readonly string[]): void {
  for (const key of Object.keys(value)) {
    if (!allowed.includes(key)) throw new SpecError(field ? `${field}.${key}` : key, 'unexpected field');
  }
}

function array(value: unknown, field: string): unknown[] {
  if (!Array.isArray(value)) throw new SpecError(field, 'expected an array');
  return value;
}

function string(value: unknown, field: string): string {
  if (typeof value !== 'string' || !value.trim()) throw new SpecError(field, 'expected a non-empty string');
  return value;
}

function strings(value: unknown, field: string): string[] {
  return array(value, field).map((entry, index) => string(entry, `${field}[${index}]`));
}

function boolean(value: unknown, field: string): void {
  if (typeof value !== 'boolean') throw new SpecError(field, 'expected a boolean');
}

function choice(value: unknown, field: string, choices: readonly string[]): void {
  if (typeof value !== 'string' || !choices.includes(value)) {
    throw new SpecError(field, `expected ${choices.join(' or ')}`);
  }
}

const emailPattern = /[^\s<>()\[\],;:@"]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)/gi;
const streetPattern = /\b\d+[a-z]?[ -]+(?:[\p{L}\p{N}.'’-]+[ \t]+){1,5}(?:street|st|road|rd|avenue|ave|boulevard|blvd|lane|ln|drive|dr|court|ct|way|place|pl|terrace|ter|circle|cir|parkway|pkwy|highway|hwy|square|sq|trail|trl)\b/iu;

function prose(value: unknown, field: string): void {
  const text = string(value, field);
  for (const [, name] of text.matchAll(emailPattern)) {
    const domain = name.toLowerCase();
    if (!domain.endsWith('.test') && domain !== 'example.com') {
      throw new SpecError(field, 'email addresses must use .test or example.com');
    }
  }
  if (streetPattern.test(text)) throw new SpecError(field, 'street addresses are forbidden');
}

export function loadBridgeSpec(path: string): BridgeSpec {
  let contents: unknown;
  try {
    contents = JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    throw new SpecError('BRIDGE_SPEC', 'could not read a JSON document');
  }
  const spec = object(contents, 'BRIDGE_SPEC');
  const blockers = array(spec.open_blocking, 'open_blocking');
  if (blockers.length) {
    throw new SpecError('open_blocking', `blocking decision ${string(blockers[0], 'open_blocking[0]')}`);
  }
  keys(spec, '', ['bridge_version', 'business', 'implementation', 'signin', 'calls', 'operations',
    'open_operation', 'limits', 'withdrawal', 'not_built', 'open_blocking']);
  if (spec.bridge_version !== 1) throw new SpecError('bridge_version', 'expected 1');

  const business = object(spec.business, 'business');
  keys(business, 'business', ['name', 'test_business']);
  string(business.name, 'business.name');
  boolean(business.test_business, 'business.test_business');
  choice(spec.implementation, 'implementation', ['in_app', 'adapter']);

  const signin = object(spec.signin, 'signin');
  keys(signin, 'signin', ['methods', 'identifier', 'new_accounts']);
  const methods = strings(signin.methods, 'signin.methods');
  if (!methods.length || new Set(methods).size !== methods.length) {
    throw new SpecError('signin.methods', 'expected one or both sign-in methods without duplicates');
  }
  for (const method of methods) choice(method, 'signin.methods', ['password', 'email_code']);
  const identifier = object(signin.identifier, 'signin.identifier');
  keys(identifier, 'signin.identifier', ['kind', 'label']);
  choice(identifier.kind, 'signin.identifier.kind', ['email', 'username']);
  string(identifier.label, 'signin.identifier.label');
  boolean(signin.new_accounts, 'signin.new_accounts');

  const calls = object(spec.calls, 'calls');
  keys(calls, 'calls', ['verify_password', 'deliver_code', 'resolve_customer', 'account']);
  const requiredCalls = ['account'];
  if (methods.includes('password')) requiredCalls.push('verify_password');
  if (methods.includes('email_code')) requiredCalls.push('deliver_code', 'resolve_customer');
  for (const name of requiredCalls) {
    if (!Object.hasOwn(calls, name)) throw new SpecError(`calls.${name}`, 'required');
  }
  for (const [name, value] of Object.entries(calls)) {
    const field = `calls.${name}`;
    const call = object(value, field);
    keys(call, field, ['status', 'existing_code', 'note']);
    choice(call.status, `${field}.status`, ['to_add', 'exists']);
    strings(call.existing_code, `${field}.existing_code`);
    prose(call.note, `${field}.note`);
  }

  const operations = array(spec.operations, 'operations');
  if (operations.length > 6) throw new SpecError('operations', 'expected at most six operations');
  const names = new Set(['get_capabilities', 'get_my_account']);
  operations.forEach((value, index) => {
    const field = `operations[${index}]`;
    const operation = object(value, field);
    keys(operation, field, ['name', 'path', 'title', 'description', 'from_actions', 'existing_code', 'status', 'requirements']);
    const name = string(operation.name, `${field}.name`);
    if (!/^[a-z][a-z0-9_]*$/.test(name) || names.has(name)) {
      throw new SpecError(`${field}.name`, 'expected a unique lowercase operation name');
    }
    names.add(name);
    const path = string(operation.path, `${field}.path`);
    if (!customerReadPath.test(path)) {
      throw new SpecError(`${field}.path`, 'expected /agent-bridge/customers/{customer_id}/<read>');
    }
    prose(operation.title, `${field}.title`);
    prose(operation.description, `${field}.description`);
    strings(operation.from_actions, `${field}.from_actions`);
    strings(operation.existing_code, `${field}.existing_code`);
    if (Object.hasOwn(operation, 'requirements')) {
      const requirementsField = `${field}.requirements`;
      array(operation.requirements, requirementsField).forEach((requirement, index) => {
        prose(requirement, `${requirementsField}[${index}]`);
      });
    }
    choice(operation.status, `${field}.status`, ['to_add', 'exists']);
  });

  boolean(spec.open_operation, 'open_operation');
  const limits = object(spec.limits, 'limits');
  keys(limits, 'limits', ['signed', 'unsigned']);
  for (const name of ['signed', 'unsigned']) {
    const value = limits[name];
    if (typeof value !== 'number' || !Number.isInteger(value) || value < 30 || value > 120) {
      throw new SpecError(`limits.${name}`, 'expected an integer from 30 to 120');
    }
  }

  const withdrawal = object(spec.withdrawal, 'withdrawal');
  keys(withdrawal, 'withdrawal', ['revoke_on']);
  strings(withdrawal.revoke_on, 'withdrawal.revoke_on');
  array(spec.not_built, 'not_built').forEach((value, index) => {
    const field = `not_built[${index}]`;
    const action = object(value, field);
    keys(action, field, ['action', 'mark', 'why']);
    string(action.action, `${field}.action`);
    choice(action.mark, `${field}.mark`, ['needs_approval']);
    prose(action.why, `${field}.why`);
  });

  return contents as BridgeSpec;
}
