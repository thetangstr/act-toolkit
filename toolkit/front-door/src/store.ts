import { createHash, randomUUID } from 'node:crypto';
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Grant } from './mcp.ts';

export class RecordAlreadyUsed extends Error {}

export type Payload = {
  [key: string]: unknown;
  jti?: string;
  iat?: number;
  exp?: number;
  accountId?: string;
  clientId?: string;
  grantId?: string;
  redirectHost?: string;
  consumed?: number;
  aud?: string | string[];
  uid?: string;
  userCode?: string;
  unusedUntil?: number;
};

export type OidcAdapter = {
  upsert(id: string, payload: Payload, expiresIn?: number): Promise<void>;
  find(id: string): Promise<Payload | undefined>;
  findByUid(uid: string): Promise<Payload | undefined>;
  findByUserCode(userCode: string): Promise<Payload | undefined>;
  consume(id: string): Promise<void>;
  destroy(id: string): Promise<void>;
  revokeByGrantId(grantId: string): Promise<void>;
};

const diskModels = ['Client', 'Grant', 'AccessToken', 'RefreshToken', 'RegistrationAccessToken'] as const;
type DiskModel = typeof diskModels[number];
type Records = Record<string, Payload>;
type Disk = Record<DiskModel, Records>;
const tokenModels = new Set<string>(['AccessToken', 'RefreshToken', 'RegistrationAccessToken']);
const seconds = () => Math.floor(Date.now() / 1000);
const digest = (value: string) => createHash('sha256').update(value).digest('hex');
const live = (record: Payload | undefined): record is Payload =>
  record !== undefined && (record.exp === undefined || record.exp > seconds());
const isDiskModel = (model: string): model is DiskModel => diskModels.some((name) => name === model);

export class FileStore {
  private readonly dir: string;
  private readonly path: string;
  private hasSnapshot = false;
  private readonly memory = new Map<string, Map<string, Payload>>();

  constructor(dir: string) {
    this.dir = dir;
    this.path = join(dir, 'authorization.json');
  }

  private read(): Disk {
    let text: string;
    try {
      text = readFileSync(this.path, 'utf8');
    } catch (error) {
      if (this.hasSnapshot || (error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
      return { Client: {}, Grant: {}, AccessToken: {}, RefreshToken: {}, RegistrationAccessToken: {} };
    }
    this.hasSnapshot = true;
    const data = JSON.parse(text) as Disk;
    for (const model of diskModels) {
      if (!data?.[model] || typeof data[model] !== 'object' || Array.isArray(data[model])) {
        throw new Error('Invalid authorization store');
      }
    }
    const expiredClients = new Set(Object.entries(data.Client)
      .filter(([, client]) => client.unusedUntil !== undefined && client.unusedUntil <= seconds())
      .map(([key]) => key.slice(1)));
    if (expiredClients.size) {
      for (const clientId of expiredClients) delete data.Client[':' + clientId];
      for (const [key, record] of Object.entries(data.RegistrationAccessToken)) {
        if (record.clientId && expiredClients.has(record.clientId)) delete data.RegistrationAccessToken[key];
      }
      this.write(data);
    }
    return data;
  }

  // The service has one writer. Keep each read, mutation, and atomic replacement in one turn.
  private write(data: Disk): void {
    mkdirSync(this.dir, { recursive: true, mode: 0o700 });
    const temp = join(this.dir, '.authorization-' + randomUUID());
    try {
      writeFileSync(temp, JSON.stringify(data), { mode: 0o600, flag: 'wx', flush: true });
      renameSync(temp, this.path);
      this.hasSnapshot = true;
    } finally {
      rmSync(temp, { force: true });
    }
  }

  adapter(model: string): OidcAdapter {
    const memory = this.memory.get(model) ?? new Map<string, Payload>();
    if (!isDiskModel(model)) this.memory.set(model, memory);
    const key = (id: string) => ':' + (tokenModels.has(model) ? digest(id) : id);
    const get = (id: string) => isDiskModel(model) ? this.read()[model][key(id)] : memory.get(key(id));
    const findInMemory = (field: 'uid' | 'userCode', value: string) =>
      [...memory.values()].find((record) => live(record) && record[field] === value);

    return {
      upsert: async (id, payload, expiresIn) => {
        const record = { ...payload };
        if (record.exp === undefined && expiresIn !== undefined) record.exp = seconds() + expiresIn;
        if (!isDiskModel(model)) {
          for (const [entry, value] of memory) {
            if (!live(value)) memory.delete(entry);
          }
          memory.set(key(id), structuredClone(record));
          return;
        }
        if (tokenModels.has(model)) record.jti = digest(id);
        const data = this.read();
        if (model === 'Client') {
          const previous = data.Client[key(id)];
          record.unusedUntil = previous ? previous.unusedUntil : seconds() + 86400;
        }
        if ((model === 'AccessToken' || model === 'RefreshToken')
          && (!record.grantId || !live(data.Grant[':' + record.grantId]))) {
          throw new Error('Cannot issue a token for an ended grant');
        }
        for (const name of diskModels) {
          for (const [entry, value] of Object.entries(data[name])) {
            if (!live(value)) delete data[name][entry];
          }
        }
        data[model][key(id)] = record;
        this.write(data);
      },
      find: async (id) => {
        const record = get(id);
        // Restore the provider's identifier from the lookup argument, never from disk.
        return live(record) ? { ...structuredClone(record), ...(tokenModels.has(model) ? { jti: id } : {}) } : undefined;
      },
      findByUid: async (uid) => structuredClone(findInMemory('uid', uid)),
      findByUserCode: async (code) => structuredClone(findInMemory('userCode', code)),
      consume: async (id) => {
        if (!isDiskModel(model)) {
          const record = memory.get(key(id));
          if (!live(record) || record.consumed !== undefined) throw new RecordAlreadyUsed();
          record.consumed = seconds();
          return;
        }
        const data = this.read();
        const record = data[model][key(id)];
        if (!live(record) || record.consumed !== undefined) throw new RecordAlreadyUsed();
        record.consumed = seconds();
        this.write(data);
      },
      destroy: async (id) => {
        if (!isDiskModel(model)) {
          memory.delete(key(id));
          return;
        }
        if (model === 'Grant') {
          await this.revokeGrant(id);
          return;
        }
        const data = this.read();
        if (!Object.hasOwn(data[model], key(id))) return;
        delete data[model][key(id)];
        if (model === 'Client') {
          for (const [entry, record] of Object.entries(data.RegistrationAccessToken)) {
            if (record.clientId === id) delete data.RegistrationAccessToken[entry];
          }
          this.removeGrants(data, this.grantIds(data, (grant) => grant.clientId === id));
        } else {
          this.write(data);
        }
      },
      revokeByGrantId: async (id) => {
        if (isDiskModel(model)) {
          // Provider revocation invokes this for both disk token types. End the whole grant atomically.
          await this.revokeGrant(id);
        } else {
          for (const [entry, value] of memory) {
            if (value.grantId === id) memory.delete(entry);
          }
        }
      },
    };
  }

  setGrantRedirectHost(grantId: string, host: string): void {
    const data = this.read();
    const grant = data.Grant[':' + grantId];
    if (!live(grant)) throw new Error('Grant is unavailable');
    grant.redirectHost = host;
    if (grant.clientId) {
      const client = data.Client[':' + grant.clientId];
      if (client) delete client.unusedUntil;
    }
    this.write(data);
  }

  async lookupAccessToken(bearer: string, resource: string): Promise<Grant | null> {
    const data = this.read();
    const token = data.AccessToken[':' + digest(bearer)];
    if (!live(token) || token.aud !== resource || !token.grantId) return null;
    const grant = data.Grant[':' + token.grantId];
    if (!live(grant) || !grant.accountId || !grant.clientId || grant.redirectHost === undefined
      || token.accountId !== grant.accountId || token.clientId !== grant.clientId) return null;
    return { customerId: grant.accountId, clientId: grant.clientId, redirectHost: grant.redirectHost };
  }

  async grantsFor(customerId: string): Promise<
    { grantId: string; clientId: string; redirectHost: string; since: string }[]
  > {
    return Object.entries(this.read().Grant).flatMap(([key, grant]) =>
      live(grant) && grant.accountId === customerId && grant.clientId && grant.iat !== undefined
        && grant.redirectHost !== undefined
        ? [{ grantId: key.slice(1), clientId: grant.clientId, redirectHost: grant.redirectHost,
          since: new Date(grant.iat * 1000).toISOString() }]
        : []);
  }

  private grantIds(data: Disk, matches: (grant: Payload) => boolean): Set<string> {
    return new Set(Object.entries(data.Grant).filter(([, record]) => matches(record))
      .map(([key]) => key.slice(1)));
  }

  private removeGrants(data: Disk, ids: Set<string>): void {
    for (const id of ids) delete data.Grant[':' + id];
    for (const model of ['AccessToken', 'RefreshToken'] as const) {
      for (const [key, record] of Object.entries(data[model])) {
        if (record.grantId && ids.has(record.grantId)) delete data[model][key];
      }
    }
    this.write(data);
    const codes = this.memory.get('AuthorizationCode');
    for (const [key, record] of codes ?? []) {
      if (record.grantId && ids.has(record.grantId)) codes?.delete(key);
    }
  }

  async revokeGrant(grantId: string): Promise<void> {
    const data = this.read();
    if (Object.hasOwn(data.Grant, ':' + grantId)) this.removeGrants(data, new Set([grantId]));
  }

  async revokeClient(customerId: string, clientId: string): Promise<void> {
    const data = this.read();
    const ids = this.grantIds(data, (record) => record.accountId === customerId && record.clientId === clientId);
    if (ids.size) this.removeGrants(data, ids);
  }

  async revokeCustomer(customerId: string): Promise<number> {
    const data = this.read();
    const ids = this.grantIds(data, (record) => record.accountId === customerId);
    if (ids.size) this.removeGrants(data, ids);
    return ids.size;
  }
}
