import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { once } from 'node:events';
import { appendFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import type { IncomingMessage, ServerResponse } from 'node:http';

type Options = {
  secret: string;
  port?: number;
  omitCalls?: string[];
  failWith?: 500 | 'timeout';
  crossAccounts?: boolean;
  digestFile?: string;
  signin?: 'email_code';
  mailboxFile?: string;
};

const businessCalls = ['verify-password', 'deliver-code', 'resolve-customer', 'account', 'bookings'];

function hash(value: string): Buffer {
  return createHash('sha256').update(value).digest();
}

function reply(response: ServerResponse, status: number, body?: object): void {
  if (body) response.setHeader('content-type', 'application/json');
  response.writeHead(status).end(body === undefined ? undefined : JSON.stringify(body));
}

async function readBody(request: IncomingMessage): Promise<Record<string, unknown>> {
  let body = '';
  request.setEncoding('utf8');
  for await (const chunk of request) body += chunk;
  const value: unknown = JSON.parse(body);
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Expected an object');
  return value as Record<string, unknown>;
}

export async function startStubBusiness(opts: Options) {
  if (!opts.secret) throw new Error('A bridge secret is required');
  const customers = ['a', 'b'].map((letter) => ({
    username: `customer-${letter}@example.test`,
    password: randomBytes(24).toString('hex'),
    id: `customer-${letter}`,
    expected: { email: `customer-${letter}@example.test` },
  }));
  const records = customers.map((customer, index) => ({
    customer_id: customer.id,
    email: customer.expected.email,
    display_name: `Test Customer ${index + 1}`,
    booking: `Fitting ${index + 1}`,
  }));
  const digest = () => hash(JSON.stringify(records)).toString('hex');
  // These fixture records are seeded once. The mailbox is separate from the business records.
  if (opts.digestFile) writeFileSync(opts.digestFile, digest() + '\n', { mode: 0o600 });
  let failure = opts.failWith;
  const mailbox: { to: string; subject: string; text: string }[] = [];
  const calls = businessCalls.filter((call) => !opts.omitCalls?.includes(call)
    && (opts.signin !== 'email_code' || call !== 'verify-password'));
  const businessName = opts.signin === 'email_code' ? 'Stub Shop' : 'Bench Fittings';
  const authorization = hash(`Bearer ${opts.secret}`);

  async function handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
    if (!timingSafeEqual(hash(request.headers.authorization ?? ''), authorization)) {
      reply(response, 401);
      return;
    }
    if (failure === 'timeout') return;
    if (failure === 500) {
      reply(response, 500);
      return;
    }
    if (request.method === 'GET' && request.url === '/agent-bridge/version') {
      reply(response, 200, { bridge_version: 1, calls });
      return;
    }

    const post = request.method === 'POST'
      ? /^\/agent-bridge\/(verify-password|deliver-code|resolve-customer)$/.exec(request.url ?? '')
      : null;
    if (post && calls.includes(post[1])) {
      const body = await readBody(request);
      switch (post[1]) {
        case 'verify-password': {
          const index = customers.findIndex((customer) =>
            customer.username === body.identifier && typeof body.password === 'string'
            && timingSafeEqual(hash(customer.password), hash(body.password)));
          if (index < 0) {
            reply(response, 401);
          } else {
            const { customer_id, email, display_name } = records[index];
            reply(response, 200, { customer_id, display_name, email });
          }
          return;
        }
        case 'deliver-code': {
          const { email, code, expires_in_minutes } = body;
          if (typeof email !== 'string' || typeof code !== 'string'
              || typeof expires_in_minutes !== 'number') {
            reply(response, 400);
            return;
          }
          if (records.some((record) => record.email === email)) {
            const subject = `Your ${businessName} sign-in code: ${code}`;
            const mail = {
              to: email,
              subject,
              text: `${subject}\nIt expires in ${expires_in_minutes} minutes.\nTest business. Synthetic data. Not a real company.`,
            };
            if (opts.mailboxFile) {
              appendFileSync(opts.mailboxFile, JSON.stringify(mail) + '\n', { mode: 0o600 });
            }
            mailbox.push(mail);
          }
          reply(response, 202);
          return;
        }
        case 'resolve-customer': {
          const customer = records.find((record) => record.email === body.email);
          if (!customer) {
            reply(response, 404);
          } else {
            const { customer_id, email, display_name } = customer;
            reply(response, 200, { customer_id, display_name, email, created: false });
          }
          return;
        }
      }
    }

    const read = request.method === 'GET'
      ? /^\/agent-bridge\/customers\/([^/]+)\/(account|bookings)$/.exec(request.url ?? '')
      : null;
    if (!read || !calls.includes(read[2])) {
      reply(response, 404);
      return;
    }
    const index = records.findIndex((record) => record.customer_id === decodeURIComponent(read[1]));
    if (index < 0) {
      reply(response, 404);
      return;
    }
    const { customer_id, email, display_name, booking } = records[opts.crossAccounts && index === 0 ? 1 : index];
    if (read[2] === 'account') {
      reply(response, 200, {
        text: `Account for ${display_name} (${email}).`,
        data: { customer_id, email, display_name },
      });
    } else {
      reply(response, 200, {
        text: `${booking} for ${email}.`,
        data: { bookings: [{ title: booking, email }] },
      });
    }
  }

  const server = createServer((request, response) => {
    void handle(request, response).catch(() => reply(response, 400));
  });
  server.listen(opts.port ?? 0, '127.0.0.1');
  await once(server, 'listening');
  const address = server.address();
  if (address === null || typeof address === 'string') throw new Error('Stub business has no TCP address');

  return {
    url: `http://127.0.0.1:${address.port}`,
    customers,
    mailbox,
    digest,
    setFailure: (value: Options['failWith']) => { failure = value; },
    close: () => new Promise<void>((resolve, reject) => {
      server.close((error) => error ? reject(error) : resolve());
      server.closeAllConnections();
    }),
  };
}
