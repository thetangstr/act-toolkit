import { createHmac, randomBytes, randomInt, timingSafeEqual } from 'node:crypto';

export const codeLifetimeMinutes = 10;
export const codeMaxAttempts = 5;
const codeLifetimeMs = codeLifetimeMinutes * 60_000;

type Entry = { digest: Buffer | null; until: number; attempts: number };

export function normalizeEmailCode(input: string): string {
  return input.replace(/[\s-]/g, '');
}

export class CodeStore {
  private readonly key = randomBytes(32);
  private readonly requests = new Map<string, Entry>();

  private digest(requestId: string, email: string, code: string): Buffer {
    return createHmac('sha256', this.key).update(JSON.stringify([requestId, email, code])).digest();
  }

  issue(requestId: string, email: string, now = Date.now()): string {
    const previous = this.requests.get(requestId);
    let code: string;
    let digest: Buffer;
    do {
      code = String(randomInt(1_000_000)).padStart(6, '0');
      digest = this.digest(requestId, email, code);
    } while (previous?.digest && timingSafeEqual(digest, previous.digest));

    // Resending replaces the code without renewing its deadline or restoring guesses.
    const entry = previous && previous.until > now
      ? previous : { digest: null, until: now + codeLifetimeMs, attempts: 0 };
    entry.digest = digest;
    this.requests.set(requestId, entry);
    return code;
  }

  verify(requestId: string, email: string, code: string, now = Date.now()): 'ok' | 'wrong' | 'expired' | 'locked' {
    const entry = this.requests.get(requestId);
    if (!entry) return 'wrong';
    if (entry.until <= now) return 'expired';
    if (entry.attempts >= codeMaxAttempts) return 'locked';
    if (!entry.digest) return 'wrong';
    if (!timingSafeEqual(this.digest(requestId, email, normalizeEmailCode(code)), entry.digest)) {
      entry.attempts++;
      return 'wrong';
    }
    entry.digest = null;
    return 'ok';
  }
}
