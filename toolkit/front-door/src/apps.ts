import knownApps from '../known-apps.json' with { type: 'json' };

type App = keyof typeof knownApps.apps;

export function strictHttpsMatch(uri: string, allowedPrefix: string): boolean {
  // Examine the raw text before URL normalisation can hide a port, case change, or dot segment.
  if (!/^https:\/\/[a-z0-9.-]+\/[^?#%\\\s\p{Cc}]*$/u.test(uri)) return false;
  const parsed = URL.parse(uri);
  if (!parsed || parsed.hostname.endsWith('.') || parsed.href !== uri) return false;
  if (parsed.pathname.split('/').some((part) => part === '.' || part === '..')) return false;
  return allowedPrefix.endsWith('/')
    ? uri.startsWith(allowedPrefix) && uri.length > allowedPrefix.length
    : uri === allowedPrefix;
}

export function describeRedirect(uri: string): { app: App | null; host: string } {
  const host = URL.parse(uri)?.hostname ?? '';
  for (const app of Object.keys(knownApps.apps) as App[]) {
    if (knownApps.apps[app].some((prefix) => strictHttpsMatch(uri, prefix))) return { app, host };
  }
  return { app: null, host };
}

export function sanitizeClientName(name: unknown): string {
  if (typeof name !== 'string') return '';
  return [...name.replace(/[\p{Cc}\p{Cf}]/gu, '').trim()].slice(0, 40).join('');
}

export function googleOnly(redirectUris: string[]): boolean {
  return redirectUris.length > 0 && redirectUris.every((uri) => describeRedirect(uri).app === 'Google');
}
