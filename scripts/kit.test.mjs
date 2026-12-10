import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { appendFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, relative } from 'node:path';
import { test } from 'node:test';
import { disallowedEmails, namesHomePath, scanShipped } from './text-scan.mjs';

const repository = join(import.meta.dirname, '..');
const toolkit = join(repository, 'toolkit');
const flat = (text) => text.replace(/\s+/g, ' ');
// A synthetic probe, built from parts so this file does not hold it whole.
const homeProbe = '/' + 'Users/synthetic/project/private.txt';
const at = (local, domain) => `${local}@${domain}`;

function temporaryDirectory(t) {
  const directory = mkdtempSync(join(tmpdir(), 'agents-welcomed-kit-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function copyToolkit(t) {
  const root = join(temporaryDirectory(t), 'toolkit');
  cpSync(toolkit, root, {
    recursive: true,
    filter: (path) => !/(?:^|\/)(node_modules|__pycache__)$/.test(path),
  });
  cpSync(join(repository, 'README.md'), join(root, '..', 'README.md'));
  return root;
}

function runCheck(root) {
  return spawnSync(process.execPath, [join(import.meta.dirname, 'check-kit.mjs'), '--root', root], {
    cwd: root,
    encoding: 'utf8',
  });
}

function listedFiles(directory) {
  return readdirSync(directory, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => relative(directory, join(entry.parentPath, entry.name)))
    .sort();
}

function deskFixture(t) {
  const directory = temporaryDirectory(t);
  const git = (...args) => {
    const result = spawnSync('git', args, { cwd: directory, encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    return result.stdout.trim();
  };
  git('init', '-q');
  const files = {
    LICENSE: 'Test desk license\n',
    'actdesk/__init__.py': '"""Pinned desk."""\n',
    'actdesk/tests/test_offline.py': '# Offline desk test\n',
    'actdesk/tests/test_adapter_live.py': '# Live desk test\n',
    'core/legacy.py': '# Legacy desk\n',
    'bench/demo.py': '# Test bed\n',
  };
  for (const [file, contents] of Object.entries(files)) {
    mkdirSync(join(directory, file, '..'), { recursive: true });
    writeFileSync(join(directory, file), contents);
  }
  git('add', '.');
  git('-c', 'user.name=Kit Test', '-c', 'user.email=kit@example.test', '-c', 'commit.gpgsign=false',
    '-c', 'core.hooksPath=/dev/null', 'commit', '-qm', 'Test desk');
  const commit = git('rev-parse', 'HEAD');
  writeFileSync(join(directory, 'actdesk', '__init__.py'), '# A local change\n');
  return { directory, commit, files };
}

test('check passes on the tree', (t) => {
  const result = runCheck(copyToolkit(t));
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /kit ok: 9 rules, 22 scenarios, 23 lifecycle scenarios/);
});

test('naming the protocol outside rules/ is allowed', (t) => {
  const root = copyToolkit(t);
  appendFileSync(join(root, 'START.md'), '\nMCP over HTTP, as Claude and ChatGPT expect.\n');
  const result = runCheck(root);
  assert.equal(result.status, 0, result.stderr);
});

test('a product name in rules/rules.md still fails', (t) => {
  const root = copyToolkit(t);
  appendFileSync(join(root, 'rules', 'rules.md'), '\nUse Stripe.\n');
  const result = runCheck(root);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /rules\/rules\.md names "Stripe"/);
});

test('version mismatch fails', (t) => {
  const root = copyToolkit(t);
  writeFileSync(join(root, 'VERSION'), '0.4.1\n');
  const result = runCheck(root);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /kit_version/);
});

function writeQuestions(root, change) {
  const directory = join(root, 'office-hours');
  mkdirSync(directory, { recursive: true });
  const question = {
    id: 'OH-01',
    scan_may_answer: false,
    options: [{ key: 'a', label: 'In-house', cost: 'Maintain the service' },
      { key: 'b', label: 'Platform', cost: 'Platform permission required' }],
    recommended: 'a',
    sources: ['P-001'],
  };
  change(question);
  writeFileSync(join(directory, 'questions.json'), JSON.stringify([question]));
}

test('the question bank can grow and question IDs remain unique', (t) => {
  const root = copyToolkit(t);
  const path = join(root, 'office-hours', 'questions.json');
  writeQuestions(root, () => {});
  const questions = JSON.parse(readFileSync(path, 'utf8'));
  questions.push({ ...questions[0], id: 'OH-100' });
  writeFileSync(path, JSON.stringify(questions));
  const expanded = runCheck(root);
  assert.equal(expanded.status, 0, expanded.stderr);
  questions.push(questions[1]);
  writeFileSync(path, JSON.stringify(questions));
  assertCheckFailure(root, /questions\.json.*OH-100.*duplicate ID/);
});

test('malformed question options, IDs, sources and policies fail the kit check', async (t) => {
  const cases = [
    ['one option', (q) => q.options.pop(), /OH-01.*at least two options/],
    ['missing cost', (q) => delete q.options[0].cost, /OH-01.*cost/],
    ['empty cost', (q) => { q.options[0].cost = ' '; }, /OH-01.*cost/],
    ['unknown recommendation', (q) => { q.recommended = 'c'; }, /OH-01.*recommendation/],
    ['missing sources', (q) => { q.sources = []; }, /OH-01.*source/],
    ['missing scan policy', (q) => delete q.scan_may_answer, /OH-01.*boolean scan_may_answer/],
    ['invalid ID', (q) => { q.id = 'OH-00'; }, /OH-00.*invalid ID/],
    ['invalid note policy', (q) => { q.options[0].requires_note = 'yes'; }, /OH-01.*requires_note.*boolean/],
    ['invalid mode', (q) => { q.docs_only = 'yes'; }, /OH-01.*docs_only.*boolean/],
  ];
  for (const [name, change, expected] of cases) {
    await t.test(name, (subtest) => {
      const root = copyToolkit(subtest);
      writeQuestions(root, change);
      const result = runCheck(root);
      assert.equal(result.status, 1);
      assert.match(result.stderr, expected);
    });
  }
});

test('a question citing P-999 fails', (t) => {
  const root = copyToolkit(t);
  writeQuestions(root, (q) => { q.sources.push('P-999'); });
  const result = runCheck(root);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /questions\.json.*P-999/);
});

// The export keeps links into toolkit/, keeps only the text of other relative links, and drops
// images from outside toolkit/, which it does not ship.
const shippedReadme = (text) => text.replace(/^!\[[^\]]*\]\((?!toolkit\/)[^)\s]+\)\n\n/gm, '')
  .replace(/\[([^\]]*)\]\((?!toolkit\/|[a-z][a-z0-9+.-]*:|#)[^)\s]+\)/gi, '$1').replaceAll('](toolkit/', '](');

test('export copies the toolkit and lists every file', (t) => {
  const destination = join(temporaryDirectory(t), 'export destination');
  const exported = join(destination, 'agents-welcomed');
  const exportScript = join(import.meta.dirname, 'export-toolkit.sh');
  mkdirSync(destination);
  const desk = deskFixture(t);
  const runExport = () => spawnSync(exportScript, [destination, '--desk-repo', desk.directory, '--desk-commit', desk.commit], {
    cwd: destination,
    encoding: 'utf8',
  });
  const result = runExport();
  assert.equal(result.status, 0, result.stderr ?? result.error);

  const manifestPath = join(exported, 'EXPORT.json');
  const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
  const exportedFiles = listedFiles(exported).filter((file) => file !== 'EXPORT.json');
  const sourceFiles = listedFiles(toolkit)
    .filter((file) => !file.split('/').some((part) => part === 'node_modules' || part === '__pycache__'));
  const head = spawnSync('git', ['rev-parse', 'HEAD'], { cwd: repository, encoding: 'utf8' });
  assert.equal(head.status, 0, head.stderr);
  assert.equal(manifest.commit, head.stdout.trim());
  assert.equal(manifest.desk_commit, desk.commit);
  assert.equal(manifest.version, '0.6.0');
  const archived = ['desk/LICENSE', 'desk/actdesk/__init__.py', 'desk/actdesk/tests/test_offline.py'];
  const rootFiles = {
    LICENSE: readFileSync(join(repository, 'LICENSE')),
    'README.md': Buffer.from(shippedReadme(readFileSync(join(repository, 'README.md'), 'utf8'))),
    // The desk is beside START.md in an export, so its links lose the leading ../ and nothing else.
    'START.md': Buffer.from(readFileSync(join(toolkit, 'START.md'), 'utf8').replaceAll('](../desk/', '](desk/')),
  };
  assert.deepEqual(exportedFiles, [...new Set([...sourceFiles, ...archived, ...Object.keys(rootFiles)])].sort());
  assert.deepEqual(Object.keys(manifest.files).sort(), exportedFiles);
  for (const file of exportedFiles) {
    const contents = readFileSync(join(exported, file));
    const source = archived.includes(file) ? Buffer.from(desk.files[file.slice('desk/'.length)])
      : rootFiles[file] ?? readFileSync(join(toolkit, file));
    assert.deepEqual(contents, source, file);
    assert.equal(manifest.files[file], createHash('sha256').update(contents).digest('hex'), file);
  }

  const originalManifest = readFileSync(manifestPath, 'utf8');
  assert.equal(runExport().status, 1);
  assert.equal(readFileSync(manifestPath, 'utf8'), originalManifest);
});

const OUTLINE = {
  reachable: {
    R1: ['P-001', 'P-013', 'P-145'],
    R2: ['P-010', 'P-014', 'P-016', 'P-137'],
    R3: ['P-012', 'P-151'],
    R4: ['P-015', 'P-023'],
    R5: ['P-017', 'P-018'],
    R6: ['P-001', 'P-016'],
    R7: ['P-021', 'P-031', 'P-149', 'P-150'],
    R8: ['P-011', 'P-025', 'P-083'],
    R9: ['P-148', 'P-152', 'P-153', 'P-158', 'P-159'],
    R10: ['P-022', 'P-024', 'P-026', 'P-030'],
    R11: ['P-027', 'P-028', 'P-157'],
    R12: ['P-029', 'P-032'],
    R13: ['P-135', 'P-136', 'P-143'],
  },
  onboarding: {
    O1: ['P-033', 'P-034', 'P-049'],
    O2: ['P-035', 'P-036', 'P-037', 'P-156'],
    O3: ['P-038', 'P-040', 'P-045', 'P-019', 'P-020'],
    O4: ['P-039', 'P-141'],
    O5: ['P-041', 'P-050', 'P-051'],
    O6: ['P-149', 'P-150', 'P-048'],
    O7: ['P-047'],
    O8: ['P-042', 'P-043', 'P-044'],
    O9: ['P-144', 'P-138', 'P-139', 'P-142', 'P-146'],
    O10: ['P-046', 'P-052', 'P-140'],
  },
};

const parts = [
  'What this gets you', 'What to decide', 'Where it goes wrong', 'The working example',
  'The check to run', 'Evidence', 'Not covered',
];

function assertCheckFailure(root, expected) {
  const result = runCheck(root);
  assert.equal(result.status, 1);
  assert.match(result.stderr, expected);
}

function headings(text) {
  return [...text.matchAll(/^## (.+)$/gm)].map((match) => match[1]);
}

test('a chapter citing an unknown P-id fails', (t) => {
  const root = copyToolkit(t);
  const guide = join(root, 'guide');
  mkdirSync(guide, { recursive: true });
  appendFileSync(join(guide, 'reachable.md'), '\nSee P-999.\n');
  assertCheckFailure(root, /guide\/reachable\.md.*unknown pitfall P-999/);

  const cleanRoot = copyToolkit(t);
  const cleanCatalogue = join(cleanRoot, 'knowledge', 'pitfalls.md');
  writeFileSync(cleanCatalogue, readFileSync(cleanCatalogue, 'utf8').replace(/^#### P-001\b/m, '#### P-999'));
  assertCheckFailure(cleanRoot, /office-hours\/questions\.json.*unknown pitfall P-001/);
});

test('every section in the design outlines exists with its P-ids', () => {
  for (const [chapter, outline] of Object.entries(OUTLINE)) {
    const text = readFileSync(join(toolkit, 'guide', `${chapter}.md`), 'utf8');
    const pitfallTable = text.split(/^## Where it goes wrong$/m)[1]?.split(/^## /m)[0] ?? '';
    for (const [section, ids] of Object.entries(outline)) {
      const rows = pitfallTable.split('\n').filter((line) => line.startsWith(`| ${section} `));
      for (const id of ids) {
        assert.ok(rows.some((row) => new RegExp(`\\b${id}\\b`).test(row)), `${section} lacks ${id}`);
      }
    }
  }
});

test('each chapter has the seven template parts in order', () => {
  for (const chapter of Object.keys(OUTLINE)) {
    const text = readFileSync(join(toolkit, 'guide', `${chapter}.md`), 'utf8');
    assert.deepEqual(headings(text), parts);
    const introduction = text.split(/^## What this gets you$/m)[1].split(/^## /m)[0];
    assert.equal(introduction.trim().split('\n').length, 3);
  }
});

test('an observed mark without date and run fails; today no mark is observed', (t) => {
  const file = 'guide/evidence.json';
  const evidence = JSON.parse(readFileSync(join(toolkit, file), 'utf8'));
  assert.deepEqual(Object.keys(evidence.chapters).sort(), ['onboarding', 'reachable']);
  for (const [chapter, outline] of Object.entries(OUTLINE)) {
    assert.deepEqual(Object.keys(evidence.chapters[chapter]), Object.keys(outline));
    for (const marks of Object.values(evidence.chapters[chapter])) {
      assert.deepEqual(Object.keys(marks).sort(), ['chatgpt', 'claude', 'gemini', 'muse']);
      for (const entry of Object.values(marks)) {
        assert.ok(['bench', 'not_tried'].includes(entry.mark));
        if (entry.mark === 'bench') {
          assert.match(entry.date, /^\d{4}-\d{2}-\d{2}$/);
          assert.ok(entry.run?.trim());
        }
      }
    }
  }
  const dated = { date: '2026-11-22', run: 'runs/example' };
  for (const entry of [{}, { date: dated.date }, { run: dated.run }, { ...dated, date: '2026-02-31' }]) {
    const root = copyToolkit(t);
    evidence.chapters.reachable.R1.claude = { mark: 'observed', ...entry };
    writeFileSync(join(root, file), JSON.stringify(evidence));
    assertCheckFailure(root, /reachable\.R1\.claude.*observed.*date and run/);
  }
});

test('a dated observed mark requires a file inside guide/evidence', async (t) => {
  const cases = [
    ['unnamed', undefined, false],
    ['missing', 'missing.md', false],
    ['directory', 'folder', false],
    ['parent traversal', '../outside.md', false],
    ['absolute path', 'absolute', false],
    ['symlink outside', 'linked.md', false],
    ['existing evidence file', 'run.md', true],
  ];
  for (const [name, file, allowed] of cases) {
    await t.test(name, (subtest) => {
      const root = copyToolkit(subtest);
      const directory = join(root, 'guide', 'evidence');
      mkdirSync(join(directory, 'folder'), { recursive: true });
      const outside = join(directory, '..', 'outside.md');
      writeFileSync(outside, 'Synthetic app evidence.\n');
      writeFileSync(join(directory, 'run.md'), 'Synthetic app evidence.\n');
      symlinkSync(outside, join(directory, 'linked.md'));

      const path = join(root, 'guide', 'evidence.json');
      const evidence = JSON.parse(readFileSync(path, 'utf8'));
      evidence.chapters.reachable.R1.claude = {
        mark: 'observed', date: '2026-11-22', run: 'synthetic run',
        file: file === 'absolute' ? outside : file,
      };
      writeFileSync(path, JSON.stringify(evidence));
      const chapter = join(root, 'guide', 'reachable.md');
      const original = readFileSync(chapter, 'utf8');
      const updated = original.replace(/^(\| R1 \| )[^\n|]+/gm, (row, prefix, offset) =>
        offset > original.indexOf('## Evidence') ? `${prefix}observed (2026-11-22, synthetic run) ` : row);
      assert.notEqual(updated, original);
      writeFileSync(chapter, updated);

      if (allowed) {
        const result = runCheck(root);
        assert.equal(result.status, 0, result.stderr);
      } else {
        assertCheckFailure(root, /reachable\.R1\.claude.*observed.*evidence file.*guide\/evidence/);
      }
    });
  }
});

test('a chapter evidence table that differs from evidence.json fails', (t) => {
  for (const chapter of Object.keys(OUTLINE)) {
    const root = copyToolkit(t);
    const path = join(root, 'guide', `${chapter}.md`);
    const text = readFileSync(path, 'utf8');
    const altered = text.replace(/^(## Evidence\n[\s\S]*?\n\| [RO]1 \| )[^\n|]+/m, (row, start) =>
      `${start}${row.includes('not_tried') ? 'bench (2026-11-22, wrong run)' : 'not_tried'} `);
    assert.notEqual(altered, text);
    writeFileSync(path, altered);
    assertCheckFailure(root, new RegExp(`guide/${chapter}\\.md.*evidence table.*evidence\\.json`));
  }
});

test('pitfalls.md keeps all 159 ids and names no private product, commit id or repository path', (t) => {
  const file = 'knowledge/pitfalls.md';
  const text = readFileSync(join(toolkit, file), 'utf8');
  const ids = [...text.matchAll(/^#### (P-\d{3})\b/gm)].map((match) => match[1]);
  assert.deepEqual(ids, Array.from({ length: 159 }, (_, index) => `P-${String(index + 1).padStart(3, '0')}`));
  assert.doesNotMatch(text, /mcp-server\/|`[0-9a-f]{8}`/i);
  for (const leak of ['mcp-server/src/index.ts', '`backend/src/service.ts`',
    'frontend/src/pages.ts', '1234abcd', '`deadbeef`']) {
    const root = copyToolkit(t);
    appendFileSync(join(root, file), `\n${leak}\n`);
    assertCheckFailure(root, /knowledge\/pitfalls\.md.*private product, commit id or path/);
  }
});

test('no email outside example.com and example.test, no key or token shape, no .env file anywhere in toolkit/', (t) => {
  const pem = ['-----BEGIN', 'PRIVATE KEY-----'].join(' ');
  const providerKey = 'sk_live_' + 'synthetic12345678';
  const cases = [
    ['deep/data.md', `Use ${at('builder', 'private.example')} instead.`, /email/],
    ['deep/data.md', `Use ${at('builder', 'notexample.com')} instead.`, /email/],
    ['deep/data.md', `Use ${at('builder', 'shop.test')} instead.`, /email/],
    ['deep/data.md', `Use ${at('builder', 'mail.example.com')} instead.`, /email/],
    ['deep/data.md', providerKey, /token/],
    ['deep/platform.txt', 'ghp_' + 'synthetic12345678', /token/],
    ['deep/platform.txt', 'sk-proj-' + 'synthetic12345678', /token/],
    ['deep/auth.json', 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.example', /token/],
    ['deep/auth.pem', pem, /key/],
    ['deep/public.pem', '-----BEGIN CERTIFICATE-----', /PEM/],
    ['deep/.env', '', /\.env/],
    ['deep/.env.local', '', /\.env/],
    ['deep/package-lock.json', JSON.stringify({ detail: providerKey }), /token/],
  ];
  for (const [file, contents, issue] of cases) {
    const root = copyToolkit(t);
    mkdirSync(join(root, 'deep'));
    writeFileSync(join(root, file), contents);
    const result = runCheck(root);
    assert.equal(result.status, 1, file);
    assert.ok(result.stderr.includes(file), result.stderr);
    assert.match(result.stderr, issue);
  }

  const root = copyToolkit(t);
  writeFileSync(join(root, 'allowed.md'), 'Use builder@example.com or builder@example.test.');
  for (const directory of ['node_modules', '__pycache__']) {
    const ignored = join(root, 'deep', directory);
    mkdirSync(ignored, { recursive: true });
    writeFileSync(join(ignored, '.env'), `${pem}\n${providerKey}\n${at('builder', 'private.example')}`);
    mkdirSync(join(ignored, 'guide'));
    writeFileSync(join(ignored, 'guide', 'extra.md'), 'P-999');
  }
  writeFileSync(join(root, 'package-lock.json'), JSON.stringify({ packages: { fixture: { integrity: providerKey } } }));
  const result = runCheck(root);
  assert.equal(result.status, 0, result.stderr);
});

test('no line is exempt from the email scan', async (t) => {
  const cases = [
    ['email with a URL prefix', 'guide/extra.md', `https://${at('jane.doe', 'private.example')}`],
    ['URL userinfo in a test fixture', 'front-door/test/apps.test.ts', `  'https://${at('user', 'claude.ai')}/api/mcp/auth_callback',`],
  ];
  for (const [name, file, contents] of cases) {
    await t.test(name, (subtest) => {
      const root = copyToolkit(subtest);
      appendFileSync(join(root, file), `\n${contents}\n`);
      assertCheckFailure(root, /contains an email outside example\.com and example\.test/);
    });
  }
});

test('the toolkit and root README reject private details', async (t) => {
  const probes = [
    ['home path', homeProbe, /private product, commit id or path/],
    ['commit ID', '0123456789abcdef'.repeat(3).slice(0, 40), /private product, commit id or path/],
    ['disallowed email', at('builder', 'private.example'), /contains an email/],
  ];
  for (const file of ['START.md', '../README.md']) {
    for (const [name, contents, issue] of probes) {
      await t.test(`${file}: ${name}`, (subtest) => {
        const root = copyToolkit(subtest);
        appendFileSync(join(root, file), `\n${contents}\n`);
        const result = runCheck(root);
        assert.equal(result.status, 1, result.stderr);
        assert.ok(result.stderr.includes(file), result.stderr);
        assert.match(result.stderr, issue);
      });
    }
  }
});

test('ordinary slash-separated prose passes the private detail scan', (t) => {
  const root = copyToolkit(t);
  appendFileSync(join(root, 'knowledge', 'pitfalls.md'), '\nDiscuss read/write/delete with the stakeholder.\n');
  const result = runCheck(root);
  assert.equal(result.status, 0, result.stderr);
});

test('START.md gives the five builder steps and both desk test commands', () => {
  const text = readFileSync(join(toolkit, 'START.md'), 'utf8');
  assert.deepEqual(headings(text), [
    '1. Plan with the shipped adapter', '2. Configure and start the desk',
    '3. Check the disposable booking system', '4. Add read-only tools if needed',
    '5. Hand it over',
  ]);
  assert.match(text, /python3 -B -m actdesk\.adaptertest/);
  assert.match(text, /python3 -B -m actdesk\.check/);
  for (const detail of ['{"env": "NAME"}', 'existing_only', 'late_slot', 'set_test_price',
    'group_availability', 'stop and wait']) {
    assert.ok(text.includes(detail), detail);
  }
  // Budget and retry details live in the adapter guide the shipped path already reads.
  assert.match(flat(text), /follow the adapter guide's budget and retry rules\./);
  assert.ok(readFileSync(join(repository, 'scripts', 'export-easy-appointments-guide.md'), 'utf8')
    .includes('retry_after'));
});

const said = (result) => result.stdout + result.stderr;

test('the kit check requires the survey', (t) => {
  const root = copyToolkit(t);
  rmSync(join(root, 'survey', 'SKILL.md'));
  assert.match(said(runCheck(root)), /missing: survey\/SKILL\.md/);
});

test('the survey instructions name no required tools', (t) => {
  const root = copyToolkit(t);
  appendFileSync(join(root, 'survey', 'walk.md'), '\nUse Python for this.\n');
  assert.match(said(runCheck(root)), /survey\/walk\.md names "Python"; the kit must not prescribe tools/);
});

test('the kit scans survey test sources for PEM headers and provider tokens', (t) => {
  const root = copyToolkit(t);
  const path = join(root, 'survey', 'tests', 'test_sources.py');
  assert.equal(runCheck(root).status, 0);
  const header = ['-----BEGIN RSA', 'PRIVATE KEY-----'].join(' ');
  const token = ['ghp_', 'placeholder'].join('');
  appendFileSync(path, `\n"${header}"\n"${token}"\n`);
  const result = runCheck(root);
  assert.equal(result.status, 1);
  assert.match(said(result), /survey\/tests\/test_sources\.py contains a PEM key or certificate header/);
  assert.match(said(result), /survey\/tests\/test_sources\.py contains a token-shaped string/);
});

test('START.md gives the shipped adapter a ten-line plan before the source boundary', () => {
  const text = readFileSync(join(toolkit, 'START.md'), 'utf8');
  const both = text.split(/^### Builder boundary$/m);
  assert.equal(both.length, 2);
  const [before, after] = both;
  assert.match(flat(before), /bundled adapter, skip the survey[\s\S]*Otherwise see the builder boundary below\./);
  assert.match(before, /\]\(\.\.\/desk\/actdesk\/adapters\/easy_appointments\.md\)/);
  assert.match(before, /\]\(\.\.\/desk\/actdesk\/README\.md#tool-results\)/);
  const example = before.match(/^(.*)\n\n```text\n([\s\S]+?)\n```$/m);
  assert.ok(example);
  assert.match(example[1], /example[^\n]*Easy!Appointments/i, 'the plan is labelled as an Easy!Appointments example');
  assert.equal(example[2].split('\n').length, 10);
  assert.doesNotMatch(before, /survey\/SKILL\.md|rules\/acceptance\.md|\.py\)/);
  assert.match(flat(after), /^\s*Don't read the desk's source beyond the adapter template, or run its maintainer tests\./);
  assert.match(after, /\]\(survey\/SKILL\.md#short-form\)/);
});

const RELAYED_YES = 'Relayed yes: the assistant shows the customer the exact terms, then maps the '
  + "customer's reply to exactly `yes` or `no`. The desk's `confirm` takes only that token "
  + '(`enum ["yes","no"]`). If the reply is unclear, ask again instead of calling `confirm`. '
  + "Never ask the assistant for the customer's words verbatim, and don't cap or parse them in "
  + 'the tool.';
const DESK_IS_SERVER = 'the desk is the server.';
const loose = (phrase) => new RegExp(phrase.split(' ')
  .map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+'), 'i');

test('START.md and the survey define a relayed yes and keep the shipped desk as the server', () => {
  for (const file of ['START.md', 'survey/SKILL.md']) {
    const text = flat(readFileSync(join(toolkit, file), 'utf8'));
    assert.ok(text.includes(RELAYED_YES), `${file} relayed-yes definition`);
    assert.ok(text.toLowerCase().includes(DESK_IS_SERVER), `${file} desk is the server`);
  }
  const [before, after] = readFileSync(join(toolkit, 'START.md'), 'utf8').split(/^### Builder boundary$/m);
  assert.ok(flat(before).includes(RELAYED_YES), 'relayed yes sits beside the identity line');
  assert.match(flat(after), /still run the shipped desk \(`python3 -m actdesk`\)/);
  assert.match(flat(after), /The desk is the server\. Don't write your own MCP server or booking tools; add read-only tools only through step 4\./);
  assert.match(flat(readFileSync(join(toolkit, 'survey', 'SKILL.md'), 'utf8')),
    /The desk is the server\. Don't write your own server or booking tools; add read-only tools only through step 4 of the start page\./);
  assert.match(after, /\]\(\.\.\/desk\/actdesk\/adapters\/template\.py\)/);
  assert.match(after, /\[`actdesk\.adaptertest`\]\(#3-check-the-disposable-booking-system\)/);
});

test('the kit check fails when START.md or the survey drops either statement', async (t) => {
  for (const file of ['START.md', 'survey/SKILL.md']) {
    for (const [name, phrase, expected] of [
      ['relayed yes', RELAYED_YES, /relayed-yes definition/],
      ['desk is the server', DESK_IS_SERVER, /statement "the desk is the server"/],
    ]) {
      await t.test(`${file} without ${name}`, (subtest) => {
        const root = copyToolkit(subtest);
        const path = join(root, file);
        const text = readFileSync(path, 'utf8');
        const pattern = loose(phrase);
        assert.match(text, pattern);
        writeFileSync(path, text.replace(pattern, ''));
        const result = runCheck(root);
        assert.equal(result.status, 1);
        assert.match(result.stderr, new RegExp(`${file.replace('.', '\\.')} must keep the ${expected.source}`));
      });
    }
  }
});

test('the shipped-adapter budget counts the first adapter guide step one links, and the others with the second figure', (t) => {
  const root = temporaryDirectory(t);
  mkdirSync(join(root, 'survey'));
  const survey = '## Short form\nSurvey steps.\n';
  writeFileSync(join(root, 'survey', 'SKILL.md'), survey);
  mkdirSync(join(root, 'adapters'));
  writeFileSync(join(root, 'adapters', 'first.md'), 'x'.repeat(1_000));
  writeFileSync(join(root, 'adapters', 'second.md'), 'x'.repeat(40_000));
  const start = ['# Start', '## 1. Plan', '[First](adapters/first.md) or [Second](adapters/second.md)',
    '### Builder boundary', '## 2. Setup', '## 3. Check', '## 4. Extend', '## 5. Handover', ''].join('\n');
  writeFileSync(join(root, 'START.md'), start);
  const result = spawnSync('python3', [join(import.meta.dirname, 'reading-budget.py'), root], { cwd: root, encoding: 'utf8' });
  assert.equal(result.status, 0, said(result));
  const size = Buffer.byteLength(start);
  assert.match(result.stdout, new RegExp(`PASS Shipped adapter: ${(size + 1_000).toLocaleString('en-US')} bytes`));
  assert.match(result.stdout, new RegExp(`INFO With second\\.md instead: ${(size + 40_000).toLocaleString('en-US')} bytes`));
  assert.match(result.stdout, new RegExp(`PASS Including short survey: ${(size + 41_000 + Buffer.byteLength(survey)).toLocaleString('en-US')} bytes`));
});

test('the shipped-adapter budget includes links in step one and rejects exactly 30,000 bytes', (t) => {
  const root = temporaryDirectory(t);
  const start = ['# Start', '## 1. Plan', '[guide](guide.md)', '[same guide](guide.md#details)',
    '### Builder boundary', '## 2. Setup', '## 3. Check', '## 4. Extend', '## 5. Handover', ''].join('\n');
  const runBudget = () => spawnSync('python3', [join(import.meta.dirname, 'reading-budget.py'), root], {
    cwd: root, encoding: 'utf8',
  });
  mkdirSync(join(root, 'survey'));
  writeFileSync(join(root, 'survey', 'SKILL.md'), '## Short form\nSurvey steps.\n');
  writeFileSync(join(root, 'START.md'), start);
  const guide = join(root, 'guide.md');
  const guideBytes = 30_000 - Buffer.byteLength(start);
  writeFileSync(guide, 'x'.repeat(guideBytes));
  const atLimit = runBudget();
  assert.equal(atLimit.status, 1, said(atLimit));
  assert.match(atLimit.stdout, /FAIL Shipped adapter: 30,000 bytes/);
  writeFileSync(guide, 'x'.repeat(guideBytes - 1));
  const belowLimit = runBudget();
  assert.equal(belowLimit.status, 0, said(belowLimit));
  assert.match(belowLimit.stdout, /PASS Shipped adapter: 29,999 bytes/);
  rmSync(guide);
  const missing = runBudget();
  assert.equal(missing.status, 1, said(missing));
  assert.match(missing.stdout, /missing or out-of-export link: guide\.md/);
});

test('the export carries the survey', (t) => {
  const destination = temporaryDirectory(t);
  const exported = join(destination, 'agents-welcomed');
  const desk = deskFixture(t);
  const args = ['--desk-repo', desk.directory, '--desk-commit', desk.commit, destination];
  const result = spawnSync(join(import.meta.dirname, 'export-toolkit.sh'), args, {
    cwd: destination,
    encoding: 'utf8',
  });
  assert.equal(result.status, 0, result.stderr ?? result.error);
  const listed = Object.keys(JSON.parse(readFileSync(join(exported, 'EXPORT.json'), 'utf8')).files);
  for (const path of ['survey/SKILL.md', 'survey/check.py', 'survey/knowledge/systems.json', 'survey/example-vendor/REPORT.md']) {
    assert.ok(listed.includes(path), path);
  }
});

function brokenLinks(exported, skip = () => false) {
  const broken = [];
  let links = 0;
  for (const file of listedFiles(exported).filter((path) => path.endsWith('.md'))) {
    for (const [, target] of readFileSync(join(exported, file), 'utf8').matchAll(/\]\(\s*<?([^)\s>]+)/g)) {
      links += 1;
      if (/^([a-z][a-z0-9+.-]*:|#)/i.test(target)) continue;
      const path = relative(exported, join(exported, file, '..', decodeURIComponent(target.split(/[#?]/)[0])));
      if (skip(path)) continue;
      if (path.startsWith('..') || !existsSync(join(exported, path))) broken.push(`${file}: ${target}`);
    }
  }
  assert.ok(links > 0, 'the export has links to check');
  return broken;
}

test('every relative link in a shipped .md resolves inside the export', async (t) => {
  const exportScript = join(import.meta.dirname, 'export-toolkit.sh');
  await t.test('toolkit, README and LICENSE', (subtest) => {
    const destination = temporaryDirectory(subtest);
    const desk = deskFixture(subtest);
    const result = spawnSync(exportScript, ['--desk-repo', desk.directory, '--desk-commit', desk.commit, destination], { encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    const exported = join(destination, 'agents-welcomed');
    const readme = readFileSync(join(exported, 'README.md'), 'utf8');
    assert.match(readme, /\[Reachable\]\(guide\/reachable\.md\)/);
    assert.doesNotMatch(readme, /docs\/images|^!/m, 'no image the export does not ship');
    // The stub desk has none of the real desk's files; the next subtest checks links into desk/.
    assert.deepEqual(brokenLinks(exported, (path) => path.startsWith('desk/')), []);
  });
  await t.test('with the bundled desk', (subtest) => {
    const destination = temporaryDirectory(subtest);
    const result = spawnSync(exportScript, [destination], { encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(brokenLinks(join(destination, 'agents-welcomed')), []);
  });
  await t.test('with the pinned desk', { skip: !process.env.ACT_DESK_REPO && 'set ACT_DESK_REPO' }, (subtest) => {
    const destination = temporaryDirectory(subtest);
    const result = spawnSync(exportScript, ['--desk-repo', process.env.ACT_DESK_REPO, destination], { encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(brokenLinks(join(destination, 'agents-welcomed')), []);
  });
});

const LOOKUP_CONTRACT = 'Lookup contract: each extension tool returns a JSON object, makes no writes, '
  + 'and gives exact prices as `price_cents` and `currency`, or `null`.';
const DESK_CALLS = "Of the desk's tools, call only `offerings`, `availability`, `my_bookings` and `status`.";
const POSITIONING = 'bookable in chat, with measured completion';
const EVALUATION_PARTS = ['**Products or services.**', '**Lookups.**', '**Workflows.**',
  '**What stays with the platform.**'];

const SLOTS_A_B = [
  { service: '1', staff: 'a', start: '2027-02-10T10:00:00-06:00' },
  { service: '1', staff: 'b', start: '2027-02-10T10:00:00-06:00' },
];

function stepFour(text) {
  return text.split(/^## 4\. /m)[1].split(/^## /m)[0];
}

test('START.md documents the lookup contract and its example follows it', (t) => {
  const step = stepFour(readFileSync(join(toolkit, 'START.md'), 'utf8'));
  assert.ok(flat(step).includes(LOOKUP_CONTRACT), 'lookup contract in step 4');
  assert.ok(flat(step).includes(`It may read other systems. ${DESK_CALLS}`), 'other systems are read; the desk view is limited');
  assert.doesNotMatch(flat(step), /Never estimate a price/);
  const example = step.match(/^```python\n([\s\S]+?)\n```$/m);
  assert.ok(example, 'step 4 example');
  const directory = temporaryDirectory(t);
  writeFileSync(join(directory, 'extensions.py'), example[1]);
  const harness = [
    'import json, sys',
    'sys.path.insert(0, sys.argv[1])',
    'import extensions',
    'SLOTS = [{"service": "1", "staff": s, "start": t} for s, t in',
    '         (("a", "2027-02-10T10:00:00-06:00"), ("b", "2027-02-10T10:00:00-06:00"),',
    '          ("a", "2027-02-10T11:00:00-06:00"))]',
    'class View:',
    '    def __getattr__(self, name):',
    '        if name not in ("offerings", "availability", "my_bookings", "status"):',
    '            raise AssertionError(f"a lookup called {name}")',
    '        return lambda *args: {"slots": SLOTS}',
    'print(json.dumps([{"name": e["name"], "annotations": e.get("annotations"),',
    '                   "found": e["handler"](None, "1", "2027-02-10", 2),',
    '                   "refused": e["handler"](None, "1", "not a date", 2)}',
    '                  for e in extensions.register(View())], allow_nan=False))',
  ].join('\n');
  const run = spawnSync('python3', ['-I', '-B', '-c', harness, directory], { encoding: 'utf8' });
  assert.equal(run.status, 0, run.stderr);
  const [entry] = JSON.parse(run.stdout);
  assert.equal(entry.annotations?.readOnlyHint, true, 'the example declares readOnlyHint');
  assert.deepEqual(entry.found, { groups: [{ start: '2027-02-10T10:00:00-06:00', slots: SLOTS_A_B }] });
  assert.deepEqual(entry.refused, { status: 'refused', reason: 'invalid_date' });
});

test('the short survey evaluates what the business exposes, with one neutral example', () => {
  const skill = readFileSync(join(toolkit, 'survey', 'SKILL.md'), 'utf8');
  const shortForm = skill.split(/^## Short form$/m)[1].split(/^## /m)[0];
  const evaluation = shortForm.split(/^### Evaluate what to expose$/m)[1];
  assert.ok(evaluation, 'the evaluation sits in the short form');
  let at = -1;
  for (const part of EVALUATION_PARTS) {
    const next = evaluation.indexOf(part);
    assert.ok(next > at, `${part} in order`);
    at = next;
  }
  assert.equal(evaluation.match(/Worked example/g)?.length, 1);
  assert.ok(flat(evaluation).includes('lookup contract'), 'lookups point to the contract');
  assert.match(flat(skill), /Start with \[the evaluation\]\(#evaluate-what-to-expose\)/);
});

test('START.md and the README say bookable in chat, with measured completion', () => {
  for (const path of [join(toolkit, 'START.md'), join(repository, 'README.md')]) {
    const text = flat(readFileSync(path, 'utf8'));
    assert.ok(text.includes(POSITIONING), path);
    assert.doesNotMatch(text, /ranks? higher|better ranking/i, path);
  }
});

test('the README keeps completion as the aim, measured by the builder check', () => {
  const text = flat(readFileSync(join(repository, 'README.md'), 'utf8'));
  assert.doesNotMatch(text, /gets a confirmed booking/, 'no present-tense capability');
  assert.match(text, /desk check measures which scripted journeys complete against a disposable copy/);
  assert.doesNotMatch(text, /payment stays? with the assistant platforms/);
  assert.ok(text.includes("Discovery and payment stay with the platform or the business's own checkout"));
});

test('the kit check enforces the lookup contract, the evaluation and the claims', async (t) => {
  const cases = [
    ['START.md', LOOKUP_CONTRACT, /START\.md must keep the lookup contract/],
    ['START.md', '"annotations": {"readOnlyHint": True},', /START\.md step 4 example must declare readOnlyHint/],
    ['START.md', DESK_CALLS, /START\.md must keep the desk calls a lookup may make in step 4/],
    ['survey/SKILL.md', '### Evaluate what to expose', /survey\/SKILL\.md must keep the evaluation/],
    ['survey/SKILL.md', '**Lookups.**', /survey\/SKILL\.md must keep the evaluation/],
    ['START.md', POSITIONING, /START\.md must say "bookable in chat, with measured completion"/],
    ['../README.md', POSITIONING, /README\.md must say "bookable in chat, with measured completion"/],
  ];
  for (const [file, phrase, expected] of cases) {
    await t.test(`${file} without ${phrase}`, (subtest) => {
      const root = copyToolkit(subtest);
      const path = join(root, file);
      const text = readFileSync(path, 'utf8');
      const pattern = loose(phrase);
      assert.match(text, pattern);
      writeFileSync(path, text.replace(pattern, ''));
      const result = runCheck(root);
      assert.equal(result.status, 1);
      assert.match(result.stderr, expected);
    });
  }
  for (const [file, claim] of [['guide/reachable.md', 'A bookable business ranks higher.'],
    ['../README.md', 'It gives you a better ranking.'], ['START.md', 'You get a higher ranking.'],
    ['guide/reachable.md', 'Bookable shops rank better.'], ['../README.md', 'It outranks the rest.']]) {
    await t.test(`${file} claiming ${claim}`, (subtest) => {
      const root = copyToolkit(subtest);
      appendFileSync(join(root, file), `\n${claim}\n`);
      const result = runCheck(root);
      assert.equal(result.status, 1);
      assert.match(result.stderr, /makes a ranking claim/);
    });
  }
});

const PINNED_DESK = /^pinned_desk_commit=([0-9a-f]{40})$/m;

test('toolkit 0.6.0 records its changes and open decisions', () => {
  assert.equal(readFileSync(join(toolkit, 'VERSION'), 'utf8').trim(), '0.6.0');
  const entry = readFileSync(join(toolkit, 'CHANGELOG.md'), 'utf8').split(/^## /m)[1];
  assert.match(entry, /^0\.6\.0\n/, 'the newest changelog entry is 0.6.0');
  for (const open of [/retention/, /enumeration/, /public exposure/, /real browser/]) {
    assert.match(flat(entry), open, `the 0.6.0 entry records ${open}`);
  }
  const [changes, decisions] = flat(entry).split('Open decisions, for the project:');
  for (const gate of [/sign_out_others/, /actdesk\.links/, /Session JWT it verifies/, /single-use assertion/,
    /purges its journal/, /never looks a guest's contact up/]) {
    assert.match(changes, gate, `the gates are listed as changes: ${gate}`);
  }
  assert.doesNotMatch(decisions, /public exposure|Journal retention|enumeration policy/, 'the gates are built, not open');
});

test('the README and changelog say Poppy and WebMCP were tried only with test clients and stubs', () => {
  const entry = flat(readFileSync(join(toolkit, 'CHANGELOG.md'), 'utf8').split(/^## /m)[1]);
  const readme = flat(readFileSync(join(repository, 'README.md'), 'utf8'));
  for (const [name, text] of [['README.md', readme], ['CHANGELOG.md', entry]]) {
    assert.match(text, /Poppy and WebMCP have been tested only with test clients and stubs, never with a real assistant or browser/, name);
    assert.doesNotMatch(text, /so assistants can find it/, `${name} claims assistant discovery`);
  }
  assert.doesNotMatch(entry, /fails on any ranking claim/, 'the ranking check matches set phrasings only');
  assert.match(entry, /3,227 lines, measured as in 0\.5, within the 0\.6 cap of 3,250 that the project set on 2026-12-08/);
  assert.doesNotMatch(entry, /over the 0\.6 cap/, 'the desk is within the cap');
  assert.match(entry, /assumes the desk's changes land as a merge commit/, 'the pin survives only a merge commit');
  assert.match(entry, /The cap was 2,650 and then 3,000 on 2026-12-07, and the 0\.5 limit was 2,000/);
  assert.doesNotMatch(entry, /Open decisions[^#]*Desk line cap/, 'the line cap is decided, not open');
  assert.match(entry, /A 0\.6 desk must start from a fresh state folder/);
});

test('the export uses the pinned desk commit unless --desk-commit names another', async (t) => {
  const pinned = readFileSync(join(import.meta.dirname, 'export-toolkit.sh'), 'utf8').match(PINNED_DESK)?.[1];
  assert.ok(pinned, 'export-toolkit.sh pins a full desk commit');
  const exportScript = join(import.meta.dirname, 'export-toolkit.sh');
  await t.test('a desk repository without the pinned commit is refused', (subtest) => {
    const destination = temporaryDirectory(subtest);
    const result = spawnSync(exportScript, ['--desk-repo', deskFixture(subtest).directory, destination], { encoding: 'utf8' });
    assert.equal(result.status, 1);
    assert.ok(result.stderr.includes(pinned), 'the refusal names the pinned commit');
    assert.deepEqual(readdirSync(destination), []);
  });
  await t.test('the real desk repository exports the pinned commit', { skip: !process.env.ACT_DESK_REPO && 'set ACT_DESK_REPO' }, (subtest) => {
    const destination = temporaryDirectory(subtest);
    const result = spawnSync(exportScript, ['--desk-repo', process.env.ACT_DESK_REPO, destination], { encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    const manifest = JSON.parse(readFileSync(join(destination, 'agents-welcomed', 'EXPORT.json'), 'utf8'));
    assert.equal(manifest.desk_commit, pinned);
  });
});

test('START.md and the README point to the desk REFERENCE.md for guest identity, Poppy and WebMCP', () => {
  for (const path of [join(toolkit, 'START.md'), join(repository, 'README.md')]) {
    const text = readFileSync(path, 'utf8');
    assert.doesNotMatch(text, /\]\([^)]*REFERENCE\.md/, `${path} names REFERENCE.md in plain text, not as a link`);
    const paragraph = text.split(/\n\s*\n/).find((part) => part.includes('desk/actdesk/REFERENCE.md'));
    assert.ok(paragraph, `${path} names desk/actdesk/REFERENCE.md`);
    for (const topic of [/guest identity/i, /\bPoppy\b/, /\bWebMCP\b/]) assert.match(flat(paragraph), topic, path);
  }
});

test('the README says how the yes works and its limit, where the desk lives, and its words', () => {
  const text = flat(readFileSync(join(repository, 'README.md'), 'utf8'));
  assert.match(text, /The desk cannot tell whether a person said yes/, 'the limit of a relayed yes');
  assert.match(text, /`approved_by`[^.]*the desk records it but cannot check it/, 'approved_by is self-reported');
  assert.match(text, /desk\/[^.]*MIT license/, 'the bundled desk and its license');
  assert.match(text, /The assistants did not find ACT's desk on their own; we added it\./, 'how a customer reached the desk, scoped to ACT');
  assert.match(text, /We have not submitted ACT to any assistant's app directory\./);
  assert.match(text, /Muse asked permission about 3 times per tool call, in our Dec 4 run/);
  const words = readFileSync(join(repository, 'README.md'), 'utf8').split(/^## Words used here$/m)[1]?.split(/^## /m)[0] ?? '';
  for (const term of ['Desk', 'Front door', 'Office hours', 'Poppy', 'WebMCP', 'Guest identity']) {
    assert.match(words, new RegExp(`^- \\*\\*${term}\\.\\*\\*`, 'm'), `glossary defines ${term}`);
  }
  assert.match(text, /vehicle details \(year, make, model, VIN\)/, 'what the Shopmonkey adapter does not do');
});

// The public repository: thetangstr/act-toolkit, with the desk bundled in desk/.
const PILOT_FORM = 'https://github.com/thetangstr/act-toolkit/issues/new?template=pilot.yml';

test('without --desk-repo, the export uses the bundled desk at the pin', (t) => {
  const pinned = readFileSync(join(import.meta.dirname, 'export-toolkit.sh'), 'utf8').match(PINNED_DESK)?.[1];
  const destination = temporaryDirectory(t);
  const result = spawnSync(join(import.meta.dirname, 'export-toolkit.sh'), [destination], { encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr);
  const exported = join(destination, 'agents-welcomed');
  const manifest = JSON.parse(readFileSync(join(exported, 'EXPORT.json'), 'utf8'));
  assert.equal(manifest.desk_commit, pinned);
  const bundled = join(repository, 'desk', 'actdesk');
  const shipped = listedFiles(join(exported, 'desk', 'actdesk'));
  assert.deepEqual(shipped, listedFiles(bundled).filter((file) => !file.split('/').includes('__pycache__')));
  for (const file of shipped.filter((path) => path !== 'adapters/easy_appointments.md')) {
    assert.deepEqual(readFileSync(join(exported, 'desk', 'actdesk', file)), readFileSync(join(bundled, file)), file);
  }
  assert.deepEqual(readFileSync(join(exported, 'desk', 'LICENSE')), readFileSync(join(repository, 'desk', 'LICENSE')), 'the export keeps the desk\'s own MIT notice');
  assert.ok(manifest.files['desk/LICENSE'], 'EXPORT.json lists desk/LICENSE');
  const another = spawnSync(join(import.meta.dirname, 'export-toolkit.sh'), ['--desk-commit', pinned, temporaryDirectory(t)], { encoding: 'utf8' });
  assert.equal(another.status, 1, '--desk-commit needs --desk-repo');
});

test('the README is written for the public repository', () => {
  const raw = readFileSync(join(repository, 'README.md'), 'utf8');
  const text = flat(raw);
  for (const [, name] of raw.matchAll(/thetangstr\/([\w.-]+)/g)) assert.match(name, /^act-toolkit(?:\.git)?$/, 'no other repository');
  assert.deepEqual(scanShipped('README.md', raw), [], 'no email or home path');
  assert.match(raw, /git clone https:\/\/github\.com\/thetangstr\/act-toolkit\.git && cd act-toolkit/);
  for (const [, target] of raw.matchAll(/\]\(\s*<?([^)\s>]+)/g)) {
    if (/^#/.test(target)) continue;
    if (/^[a-z][a-z0-9+.-]*:/i.test(target)) {
      assert.match(target, /^https:\/\/(github\.com\/thetangstr\/act-toolkit\b|thetangstr\.github\.io\/act-toolkit\/)/, `${target} stays in the public repository or its page`);
      continue;
    }
    assert.ok(existsSync(join(repository, decodeURIComponent(target.split(/[#?]/)[0]))), `${target} resolves in the repository`);
  }
  // The limits stay visible.
  assert.match(text, /Easy!Appointments/);
  assert.match(text, /earlier test build of the desk/);
  assert.match(text, /practice hold[^.]*never booked/);
  assert.match(text, /this release's ChatGPT path has never been run end to end/);
  assert.match(text, /manual connector setup/);
  assert.doesNotMatch(text, /developer mode/i, "the Dec 4 evidence shows no developer-mode switch");
  assert.match(text, /no live Shopmonkey/i);
  assert.match(text, /no payment/i);
  // The only images are the terminal demo (docs/demo.gif, rendered from scripts/demo.sh's output) and the CI badge.
  const images = [...raw.matchAll(/!\[[^\]]*\]\(\s*<?([^)\s>]*)/g)].map(([, src]) => src);
  const allowed = ['docs/demo.gif', 'https://github.com/thetangstr/act-toolkit/actions/workflows/ci.yml/badge.svg'];
  assert.deepEqual(images.filter((src) => !allowed.includes(src)), [], 'no other images: what ChatGPT displayed is quoted as text');
  for (const src of allowed) assert.ok(images.filter((image) => image === src).length <= 1, `${src} at most once`);
  assert.doesNotMatch(raw, /<img\b|<picture\b/i, 'no HTML images');
  const quoted = raw.split('\n').filter((line) => line.startsWith('>')).join(' ');
  for (const words of ['Your booking is confirmed!', 'Booking confirmation ID: EA-9', 'Approve and book']) {
    assert.ok(quoted.includes(words), `the README quotes "${words}"`);
  }
  assert.match(text, /what ChatGPT displayed[^.]*Dec 4, 2026|Dec 4, 2026[^.]*what ChatGPT displayed/i, 'the quotes are dated and attributed');
  const beforeQuote = flat(raw.split('\n>')[0]);
  assert.match(beforeQuote, /practice hold[^.]*never booked/, 'the practice card is labelled before it is quoted');
  assert.doesNotMatch(raw, /^## Where it works today$/m);
  assert.match(raw, /^## What we saw on Dec 4, 2026$/m, 'the status heading is historical');
  for (const assistant of ['Gemini', 'Muse', 'Claude']) {
    assert.match(raw, new RegExp(`^\\| ${assistant} \\|.*Dec 4 run`, 'm'), `the ${assistant} row names its dated run`);
  }
  for (const count of text.match(/[^.]*\b3 times\b[^.]*/g) ?? []) {
    assert.match(count, /about 3 times per tool call, in our Dec 4 run/, count);
  }
  assert.match(raw, new RegExp(`^## Contact\\n[\\s\\S]*${PILOT_FORM.replace(/[.?]/g, '\\$&')}`, 'm'), 'a Contact section with the pilot form');
});

test('the pilot-request issue form asks for the pilot details and warns that issues are public', () => {
  const form = readFileSync(join(repository, '.github', 'ISSUE_TEMPLATE', 'pilot.yml'), 'utf8');
  assert.match(form, /^name: Pilot request$/m);
  assert.match(form, /public/i);
  assert.match(form, /private/i);
  for (const id of ['shop', 'city', 'booking-system', 'job', 'contact']) assert.match(form, new RegExp(`^\\s+id: ${id}$`, 'm'), id);
  const required = [...form.matchAll(/^\s+id: (\S+)[\s\S]*?required: (true|false)/gm)].map(([, id, value]) => [id, value]);
  assert.deepEqual(Object.fromEntries(required.filter(([id]) => ['shop', 'city'].includes(id))), { shop: 'false', city: 'false' });
  const config = readFileSync(join(repository, '.github', 'ISSUE_TEMPLATE', 'config.yml'), 'utf8');
  assert.match(config, /^blank_issues_enabled: false$/m, 'every issue goes through a form that warns it is public');
});

// What scripts/../ ships: build the public repository from these paths only.
const shippedPaths = ['README.md', 'NOTICE.md', 'LICENSE', '.gitignore', '.github', 'scripts', 'toolkit', 'desk'];
const binary = /\.(?:png|webp|jpe?g|gif|woff2?|ico|pdf)$/i;

function shippedTextFiles() {
  const files = [];
  for (const path of shippedPaths) {
    const full = join(repository, path);
    if (!existsSync(full)) continue;
    const entries = statSync(full).isDirectory() ? listedFiles(full).map((file) => join(path, file)) : [path];
    for (const file of entries) {
      if (/(?:^|\/)(?:node_modules|__pycache__)\//.test(file) || binary.test(file)) continue;
      files.push(file);
    }
  }
  return files;
}

test('the text scan catches synthetic probes and passes ordinary text', () => {
  assert.deepEqual(disallowedEmails(`${at('a', 'example.test')} ${at('b', 'Example.com')}`), []);
  assert.equal(disallowedEmails(`${at('a', 'shop.test')} https://${at('user', 'claude.ai')}/x`).length, 2);
  assert.deepEqual(disallowedEmails(`f"${at('guest-{token}', 'guest.invalid')}"`), [], 'the desk computes guest placeholders');
  assert.equal(namesHomePath(homeProbe), true);
  assert.equal(namesHomePath('/' + 'Volumes/disk/x'), true);
  assert.equal(namesHomePath('/usr/local/bin'), false);
});

test('every shipped text file is free of non-allowed emails and home paths', () => {
  const files = shippedTextFiles();
  assert.ok(files.includes('README.md') && files.some((file) => file.startsWith('desk/')) && files.includes('scripts/kit.test.mjs'));
  const problems = files.flatMap((file) => scanShipped(file, readFileSync(join(repository, file), 'utf8')));
  assert.deepEqual(problems, []);
});

test('NOTICE.md names the marks, no affiliation and the font licence, and no screenshots ship', () => {
  const text = flat(readFileSync(join(repository, 'NOTICE.md'), 'utf8'));
  assert.doesNotMatch(text, /screenshot/i);
  assert.ok(!existsSync(join(repository, 'docs', 'images')), 'no interface images ship');
  for (const mark of ['ChatGPT', 'Gemini', 'Claude', 'Muse', 'Shopmonkey', 'Easy!Appointments']) assert.ok(text.includes(mark), mark);
  assert.match(text, /not affiliated/);
  assert.match(text, /OFL/);
});

test('TRY.md calls its by-hand section a developer outline, and START.md links each adapter guide where the builder chooses', () => {
  const tryText = flat(readFileSync(join(toolkit, 'TRY.md'), 'utf8'));
  assert.match(tryText, /developer outline/i);
  const before = readFileSync(join(toolkit, 'START.md'), 'utf8').split('### Builder boundary')[0];
  const choice = before.split('\n\n').find((paragraph) => paragraph.includes('bundled adapter')) ?? '';
  assert.match(flat(choice), /\[Easy!Appointments\]\([^)]*adapters\/easy_appointments\.md\)/, 'the Easy!Appointments guide at the choice');
  assert.match(flat(choice), /\[Shopmonkey\]\([^)]*adapters\/shopmonkey\.md\), tried only on a simulator/, 'the Shopmonkey guide and its caveat at the choice');
  assert.doesNotMatch(before, /Quote the\s+\[adapter guide\]/, 'no builder is sent to one adapter\'s guide');
});

function startLinkProblems(directory) {
  const problems = [];
  for (const [, target] of readFileSync(join(directory, 'START.md'), 'utf8').matchAll(/\]\(([^\s)]+)\)/g)) {
    if (/^[a-z][a-z0-9+.-]*:/i.test(target)) continue;
    const [path, fragment] = target.split('#');
    const file = path ? join(directory, decodeURIComponent(path)) : join(directory, 'START.md');
    if (!existsSync(file)) {
      problems.push(target);
    } else if (fragment && file.endsWith('.md')) {
      const slugs = [...readFileSync(file, 'utf8').matchAll(/^#+ (.+)$/gm)]
        .map(([, heading]) => heading.trim().toLowerCase().replace(/[^\w\- ]/g, '').replaceAll(' ', '-'));
      if (!slugs.includes(fragment)) problems.push(target);
    }
  }
  return problems;
}

test('START.md links resolve in this repository and in an export', (t) => {
  assert.deepEqual(startLinkProblems(toolkit), [], 'in this repository');
  const destination = temporaryDirectory(t);
  const result = spawnSync(join(import.meta.dirname, 'export-toolkit.sh'), [destination], { encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr);
  const exported = join(destination, 'agents-welcomed');
  assert.deepEqual(startLinkProblems(exported), [], 'in the export');
  assert.doesNotMatch(readFileSync(join(exported, 'START.md'), 'utf8'), /\]\(\.\.\//, 'no link leaves the export');
  // EXPORT.json holds commit IDs, which the kit check rejects by design; the links are what this checks.
  rmSync(join(exported, 'EXPORT.json'));
  const check = spawnSync('node', [join(import.meta.dirname, 'check-kit.mjs'), '--root', exported], { encoding: 'utf8' });
  assert.equal(check.status, 0, said(check));
});

test('TRY.md curl commands bypass inherited proxies, so its loopback promise holds', () => {
  const text = readFileSync(join(repository, 'toolkit', 'TRY.md'), 'utf8');
  const commands = text.split('\n').filter((line) => /^\s*curl\b/.test(line));
  assert.ok(commands.length > 0, 'TRY.md has a curl command');
  for (const line of commands) assert.match(line, /--noproxy '\*'/, line);
});
