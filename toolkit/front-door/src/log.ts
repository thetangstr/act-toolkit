export type LogFields = {
  time: string;
  method: string;
  operation: string | null;
  outcome: string;
  revision: string | null;
  origin_present: boolean;
  ua_family: string;
  client_id: string | null;
  redirect_host: string | null;
  customer_hash: string | null;
};

const fields = {
  time: 'string',
  method: 'string',
  operation: 'nullable',
  outcome: 'string',
  revision: 'nullable',
  origin_present: 'boolean',
  ua_family: 'string',
  client_id: 'nullable',
  redirect_host: 'nullable',
  customer_hash: 'nullable',
} as const;

export function logRequest(values: LogFields): void {
  for (const key of Reflect.ownKeys(values)) {
    if (!Object.hasOwn(fields, key)) throw new Error('Unexpected request log field');
  }
  const entry = Object.fromEntries(Object.entries(fields).map(([key, kind]) => {
    const value = values[key as keyof LogFields];
    const valid = Object.hasOwn(values, key) && (kind === 'nullable'
      ? value === null || typeof value === 'string'
      : typeof value === kind);
    if (!valid) throw new Error(`Invalid request log field: ${key}`);
    return [key, value];
  }));
  process.stdout.write(`${JSON.stringify(entry)}\n`);
}
