import { createHmac, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { CallToolResult } from '@modelcontextprotocol/server';
import type { Desk } from './config.ts';

// Offerings and availability work without a customer; the other desk tools need sign-in.
export const openDeskTools = new Set(['offerings', 'availability']);

type Schema = { type: string; format?: string; enum?: string[]; minimum?: number; description?: string };
type Tool = { name: string; title: string; description: string; annotations: Record<string, boolean>;
  required: string[]; properties: Record<string, Schema> };

const text = { type: 'string' };
const contact = { type: 'string', description: 'For a new customer: their name, plus a phone or email.' };
const day = { type: 'string', format: 'date' };
const read = { readOnlyHint: true, openWorldHint: false };
const write = { readOnlyHint: false, destructiveHint: false, openWorldHint: false };
const tools: Tool[] = [
  { name: 'offerings', title: 'Services and prices', annotations: read, required: [], properties: {},
    description: 'List the services, prices, rules and payment terms.' },
  { name: 'availability', title: 'Open times', annotations: read, required: ['service', 'day_from', 'day_to'],
    properties: { service: text, day_from: day, day_to: day, staff: text },
    description: 'Find open start times for a service, for up to seven days.' },
  // A desk that creates customers at quote marks quote as a write, so the front door does too.
  { name: 'quote', title: 'Exact terms', annotations: write, required: [],
    properties: { kind: { type: 'string', enum: ['book', 'change', 'cancel'] }, service: text, start: text,
      reference: text, staff: text, party: { type: 'integer', minimum: 1 }, name: contact, phone: contact, email: contact },
    description: 'Get the exact terms and an approval ID to book, change or cancel. Show the customer the terms and the ask.' },
  { name: 'confirm', title: 'Confirm', required: ['approval_id', 'answer'],
    annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: true, openWorldHint: false },
    properties: { approval_id: text, answer: { type: 'string', enum: ['yes', 'no'] },
      approved_by: { type: 'string', enum: ['person', 'agent'] } },
    description: 'Relay the customer’s yes or no to a quote they have seen.' },
  { name: 'my_bookings', title: 'My bookings', annotations: read, required: [], properties: {},
    description: 'List the signed-in customer’s live bookings.' },
  { name: 'status', title: 'Booking status', annotations: read, required: ['reference'], properties: { reference: text },
    description: 'Read one of the customer’s bookings by reference.' },
  { name: 'claim_start', title: 'Link bookings by phone', annotations: write, required: ['phone'], properties: { phone: text },
    description: 'Send a 6-digit code to the phone on the customer’s bookings.' },
  // Like the desk: signing every other assistant out is the kind of call a host should ask about first.
  { name: 'claim_finish', title: 'Enter the phone code', annotations: { ...write, destructiveHint: true },
    required: ['phone', 'code'], properties: { phone: text, code: text, sign_out_others: { type: 'boolean' } },
    description: 'Link the customer’s bookings with the code sent to their phone. '
      + 'Set sign_out_others to true to unlink every other assistant or browser from this customer.' },
];

function choices(desks: Map<string, Desk>): string {
  return [...desks].map(([id, desk]) => `${desk.name} (${id})`).join(', ');
}

export function deskCatalogue(desks: Map<string, Desk>) {
  const business: Schema = { type: 'string', enum: [...desks.keys()], description: `The business: ${choices(desks)}.` };
  return tools.map(({ name, title, description, annotations, properties, required }) => ({
    name, title, annotations,
    description: `${description} Businesses: ${choices(desks)}.`,
    inputSchema: { type: 'object' as const, properties: { business, ...properties }, required: ['business', ...required] },
  }));
}

// The key for customer references: 32 bytes in DATA_DIR, created with mode 0600 on first run. It must never change.
export function deskRefKey(dataDir: string): Buffer {
  const path = join(dataDir, 'desk-ref.key');
  mkdirSync(dataDir, { recursive: true, mode: 0o700 });
  try {
    writeFileSync(path, randomBytes(32), { mode: 0o600, flag: 'wx', flush: true });
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
  }
  const key = readFileSync(path);
  if (key.length !== 32) throw new Error(`${path} is damaged; restore it from a backup`);
  return key;
}

// Each desk sees its own opaque reference for a customer, so desks cannot join their records on it.
function customerRef(key: Buffer, business: string, subject: string): string {
  return createHmac('sha256', key).update(`ref/v1\0${business}\0${subject}`).digest('base64url');
}

// The signed, single-use ACT-Door-Assertion the desk checks instead of a secret (desk REFERENCE.md, "Front-door
// assertions"): base64url JSON {v, aud, ref?, iat, exp, jti}, a dot, and base64url HMAC-SHA256 of
// "act-door/v1\0" + the payload part, keyed by the desk's secret. It lives 60 s and its jti is never reused.
export function doorAssertion(secret: string, business: string, ref: string | undefined,
  now = Date.now(), jti = randomBytes(16).toString('base64url')): string {
  const iat = Math.floor(now / 1000);
  const payload = Buffer.from(JSON.stringify({ v: 1, aud: business, ...(ref === undefined ? {} : { ref }), iat, exp: iat + 60, jti }))
    .toString('base64url');
  return `${payload}.${createHmac('sha256', secret).update(`act-door/v1\0${payload}`).digest('base64url')}`;
}

const replyLimit = 1 << 20;

async function readReply(response: Response): Promise<unknown> {
  const chunks: Uint8Array[] = [];
  let size = 0;
  for await (const chunk of response.body ?? []) {
    size += chunk.byteLength;
    if (size > replyLimit) throw new Error('Desk reply is over 1 MB');
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

function refusal(message: string, data?: Record<string, unknown>): CallToolResult {
  return { isError: true, content: [{ type: 'text', text: message }], ...(data ? { structuredContent: data } : {}) };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// Forward one desk tool call with a front-door assertion and brand the result.
export async function forwardToDesk(desks: Map<string, Desk>, key: Buffer, name: string, input: unknown, meta: unknown,
  subject: string | undefined, timeoutMs = 60_000): Promise<CallToolResult> {
  const { business, ...args } = isObject(input) ? input : {};
  const desk = typeof business === 'string' ? desks.get(business) : undefined;
  if (!desk) {
    return refusal(`Unknown business. Choose one of: ${choices(desks)}.`, { status: 'refused', reason: 'unknown_business' });
  }
  const { progressToken: _, ...forwardedMeta } = isObject(meta) ? meta : {};
  const unavailable = refusal(`${desk.name} is temporarily unavailable. Please try again later.`);
  try {
    // Built inside the try, so a bad header value never reaches the client in an error.
    const ref = subject !== undefined && !openDeskTools.has(name) ? customerRef(key, business as string, subject) : undefined;
    const headers = new Headers({
      'act-door-assertion': doorAssertion(desk.secret, business as string, ref), 'content-type': 'application/json',
      accept: 'application/json, text/event-stream', 'mcp-protocol-version': '2025-11-25',
    });
    const response = await fetch(desk.url + '/mcp', {
      method: 'POST', headers, redirect: 'error', signal: AbortSignal.timeout(timeoutMs),
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call',
        params: { name, arguments: args, ...(Object.keys(forwardedMeta).length ? { _meta: forwardedMeta } : {}) } }),
    });
    if (response.status !== 200 || !response.headers.get('content-type')?.startsWith('application/json')) {
      await response.body?.cancel();
      return unavailable;
    }
    const reply = await readReply(response);
    if (isObject(reply) && isObject(reply.error)) {
      return refusal(`${desk.name} could not accept those details. Check them and try again.`);
    }
    const payload = isObject(reply) && isObject(reply.result) ? reply.result.structuredContent : undefined;
    if (!isObject(payload)) return unavailable;
    const branded = { ...payload, business: desk.name };
    return { content: [{ type: 'text', text: JSON.stringify(branded) }], structuredContent: branded };
  } catch {
    return unavailable;
  }
}
