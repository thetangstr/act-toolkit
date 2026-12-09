import { createHmac } from 'node:crypto';
import type { BridgeSpec, Config } from './config.ts';

export function protectedResourceMetadata(config: Config, spec: BridgeSpec): object {
  return {
    resource: config.resource,
    authorization_servers: [config.publicUrl],
    resource_name: spec.business.name,
    scopes_supported: ['account'],
    bearer_methods_supported: ['header'],
  };
}

export function benchMarkerPath(company: string | null): string {
  return '/.well-known/agents-welcomed-bench' + (company ? '/' + company : '');
}

export function benchMarker(config: Config): { proof: string } | null {
  if (!config.bench) return null;
  return { proof: createHmac('sha256', config.bench.token).update(config.resource).digest('hex') };
}

type Setup = { last_checked: string; steps: string[] };

function escapeHtml(value: string): string {
  return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}

export function setupPage(config: Config, spec: BridgeSpec, steps: object): string {
  const name = escapeHtml(spec.business.name);
  const address = escapeHtml(config.resource);
  const bench = spec.business.test_business || config.bench
    ? '<p><strong>Test business. Synthetic data. Not a real company.</strong></p>' : '';
  const sections = Object.entries(steps as Record<string, Setup>).map(([app, entry]) =>
    `<section>
      <h2>${escapeHtml(app)}</h2>
      <p>Documentation checked <time datetime="${escapeHtml(entry.last_checked)}">${escapeHtml(entry.last_checked)}</time>.</p>
      <ol>${entry.steps.map((step) => `<li>${escapeHtml(step)}</li>`).join('')}</ol>
    </section>`).join('\n');

  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Connect to ${name}</title>
  <style>
    body { max-width: 46rem; margin: 2rem auto; padding: 0 1rem; font: 1rem/1.55 system-ui, sans-serif; }
    code { overflow-wrap: anywhere; }
    section { margin-block: 1.5rem; }
  </style>
</head>
<body>
  <main>
    <h1>Connect to ${name}</h1>
    ${bench}
    <p>Use this read-only connection to check your account and other available information from your assistant.</p>
    <p>Connection address <code>${address}</code></p>
    <p>Menu names change. Check your assistant’s settings if a label has moved.</p>
    ${sections}
  </main>
</body>
</html>`;
}
