// Checks the toolkit's structure and the neutrality of its rules and scenarios.
// Run: node scripts/check-kit.mjs [--root DIR]
import { existsSync, readFileSync, readdirSync, realpathSync, statSync } from 'node:fs';
import { basename, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { disallowedEmails } from './text-scan.mjs';

const args = process.argv.slice(2);
if (args.length !== 0 && (args.length !== 2 || args[0] !== '--root' || !args[1])) {
  console.error('FAIL usage: node scripts/check-kit.mjs [--root DIR]');
  process.exit(1);
}

const root = args.length ? resolve(args[1]) : join(import.meta.dirname, '..', 'toolkit');
const siblingReadme = join(root, '..', 'README.md');
const rootReadme = existsSync(siblingReadme) ? siblingReadme : join(import.meta.dirname, '..', 'README.md');
const refs = ['rules', 'acceptance', 'lifecycle', 'integration-plan', 'host-notes'];
const banned = [
  'TypeScript', 'JavaScript', 'Node', 'Python', 'Ruby', 'Rust', 'Vercel', 'Stripe', 'Shopify',
  'SQLite', 'Postgres', 'cloudflared', 'ngrok', 'MCP', 'subagent', 'Claude', 'ChatGPT',
];
const errors = [];
function read(path) {
  try {
    return readFileSync(path, 'utf8');
  } catch (error) {
    const label = relative(root, path);
    errors.push(error.code === 'ENOENT' ? `missing: ${label}` : `cannot read ${label}: ${error.code}`);
    return '';
  }
}

const version = read(join(root, 'VERSION')).trim();
const texts = Object.fromEntries(refs.map((r) => [r, read(join(root, 'rules', `${r}.md`))]));

// rules.md: exactly R1..R9
const ruleIds = [...texts.rules.matchAll(/^## (R\d+)\b/gm)].map((m) => m[1]);
const wantRules = Array.from({ length: 9 }, (_, i) => `R${i + 1}`);
if (ruleIds.join() !== wantRules.join()) errors.push(`rules.md headings are [${ruleIds}] but must be [${wantRules}]`);

// acceptance.md: every scenario present and complete, every rule covered
const sections = texts.acceptance.split(/^(?=## S\d+\b)/m).filter((s) => /^## S\d+\b/.test(s));
const scenarioIds = sections.map((s) => s.match(/^## (S\d+)/)[1]);
const wantScenarios = Array.from({ length: 22 }, (_, i) => `S${i + 1}`);
if (scenarioIds.join() !== wantScenarios.join()) errors.push(`acceptance.md headings are [${scenarioIds}] but must be [${wantScenarios}]`);
const covered = new Set();
for (const s of sections) {
  const id = s.match(/^## (S\d+)/)[1];
  for (const word of ['Given', 'When', 'Then', 'Evidence']) {
    if (!new RegExp(`\\b${word}\\b`).test(s)) errors.push(`${id} lacks "${word}"`);
  }
  const rule = s.match(/^Rule: (R[1-9])\s*$/m);
  if (rule) covered.add(rule[1]);
  else errors.push(`${id} lacks a "Rule: R<n>" line`);
}
for (const r of wantRules) if (!covered.has(r)) errors.push(`no scenario covers ${r}`);

// lifecycle.md: C1..C23, each complete and tied to a rule
const cSections = texts.lifecycle.split(/^(?=## C\d+\b)/m).filter((s) => /^## C\d+\b/.test(s));
const cIds = cSections.map((s) => s.match(/^## (C\d+)/)[1]);
const wantC = Array.from({ length: 23 }, (_, i) => `C${i + 1}`);
if (cIds.join() !== wantC.join()) errors.push(`lifecycle.md headings are [${cIds}] but must be [${wantC}]`);
for (const s of cSections) {
  const id = s.match(/^## (C\d+)/)[1];
  for (const word of ['Given', 'When', 'Then', 'Evidence']) {
    if (!new RegExp(`\\b${word}\\b`).test(s)) errors.push(`${id} lacks "${word}"`);
  }
  if (!/^Rule: (R[1-9])\s*$/m.test(s)) errors.push(`${id} lacks a "Rule: R<n>" line`);
}

// VERSION and the evidence record must agree.
if (version !== '0.6.0') errors.push('VERSION must be 0.6.0');
if (!texts.acceptance.includes(`"kit_version": "${version}"`)) errors.push(`acceptance.md evidence record does not carry kit_version ${version}`);
// every stage named in the evidence record must be defined in host-notes.md
for (const stage of (texts.acceptance.match(/"stage": "([^"]+)"/)?.[1] ?? '').split(' | ')) {
  if (!new RegExp(`^\\| ${stage} \\|`, 'm').test(texts['host-notes'])) errors.push(`host-notes.md does not define stage "${stage}"`);
}

// The rules and scenarios name no required tools.
for (const ref of ['rules', 'acceptance', 'lifecycle']) {
  for (const word of banned) {
    if (new RegExp(`\\b${word}\\b`, 'i').test(texts[ref])) errors.push(`rules/${ref}.md names "${word}"; the kit must not prescribe tools`);
  }
}

const questionsFile = 'office-hours/questions.json';
const rawQuestions = read(join(root, questionsFile));
const catalogueFile = 'knowledge/pitfalls.md';
const catalogue = read(join(root, catalogueFile));
const knownPitfalls = new Set([...catalogue.matchAll(/^#### (P-\d{3})\b/gm)].map((match) => match[1]));
const nonempty = (value) => typeof value === 'string' && Boolean(value.trim());
try {
  const questions = JSON.parse(rawQuestions);
  if (!Array.isArray(questions) || !questions.length) {
    errors.push(`${questionsFile} must contain a question array`);
  } else {
    const ids = new Set();
    for (const [index, question] of questions.entries()) {
      const label = `${questionsFile} ${question?.id ?? `row ${index + 1}`}`;
      const id = question?.id;
      if (typeof id !== 'string' || !/^OH-(?:0[1-9]|[1-9][0-9]+)$/.test(id)) {
        errors.push(`${label} invalid ID`);
      } else if (ids.has(id)) {
        errors.push(`${label} duplicate ID`);
      } else {
        ids.add(id);
      }
      if (typeof question?.scan_may_answer !== 'boolean') errors.push(`${label} needs boolean scan_may_answer`);
      if (question?.docs_only !== undefined && typeof question.docs_only !== 'boolean') {
        errors.push(`${label} docs_only must be boolean`);
      }
      const options = Array.isArray(question?.options) ? question.options : [];
      const keys = new Set(options.map((option) => option?.key).filter(nonempty));
      if (keys.size < 2 || keys.size !== options.length) errors.push(`${label} needs at least two options with distinct keys`);
      if (options.some((option) => !nonempty(option?.cost))) errors.push(`${label} needs a cost on every option`);
      if (options.some((option) => option?.requires_note !== undefined && typeof option.requires_note !== 'boolean')) {
        errors.push(`${label} option requires_note must be boolean`);
      }
      if (!keys.has(question?.recommended)) errors.push(`${label} recommendation must name an option`);
      if (!Array.isArray(question?.sources) || !question.sources.length || !question.sources.every(nonempty)) {
        errors.push(`${label} needs at least one source`);
      }
    }
    checkPitfallReferences(questionsFile, JSON.stringify(questions));
  }
} catch (error) {
  if (rawQuestions) errors.push(`${questionsFile} is not valid JSON: ${error.message}`);
}

function checkPitfallReferences(file, text) {
  for (const id of new Set(text.match(/\bP-\d{3}\b/g))) {
    if (!knownPitfalls.has(id)) errors.push(`${file} cites unknown pitfall ${id}`);
  }
}

const start = read(join(root, 'START.md'));
const steps = [...start.matchAll(/^## (\d)\. /gm)].map((match) => match[1]);
if (steps.join() !== '1,2,3,4,5' || [...start.matchAll(/^## /gm)].length !== 5) {
  errors.push('START.md must have exactly five numbered steps');
}
// In this repository the desk is at ../desk/ from START.md; in an export it is beside START.md.
const desk = existsSync(join(root, 'desk')) ? 'desk/' : '../desk/';
const shippedLinks = [
  `${desk}actdesk/adapters/easy_appointments.md`,
  `${desk}actdesk/adapters/shopmonkey.md`,
  `${desk}actdesk/README.md#tool-results`,
  `${desk}actdesk/templates/desk.json`,
  `${desk}actdesk/templates/START.sh`,
];
const surveyLinks = [
  'survey/SKILL.md#short-form',
  `${desk}actdesk/adapters/template.py`,
  '#3-check-the-disposable-booking-system',
];
const startParts = start.split(/^### Builder boundary[ \t]*$/m);
if (startParts.length !== 2) {
  errors.push('START.md must have one Builder boundary');
} else {
  for (const [index, expected] of [shippedLinks, surveyLinks].entries()) {
    const links = [...startParts[index].matchAll(/\]\(([^\s)]+)\)/g)].map(([, target]) => target);
    for (const target of expected) {
      if (!links.includes(target)) errors.push(`START.md must link ${target} on its builder path`);
    }
    for (const target of links) {
      if (!expected.includes(target)) errors.push(`START.md has an unexpected link to ${target} on its builder path`);
    }
  }
}

// A builder reads only START.md and the survey before writing code, so both keep
// how an approval reaches confirm and that the shipped desk is the server.
const relayedYes = 'Relayed yes: the assistant shows the customer the exact terms, then maps the '
  + "customer's reply to exactly `yes` or `no`. The desk's `confirm` takes only that token "
  + '(`enum ["yes","no"]`). If the reply is unclear, ask again instead of calling `confirm`. '
  + "Never ask the assistant for the customer's words verbatim, and don't cap or parse them in "
  + 'the tool.';
for (const file of ['START.md', 'survey/SKILL.md']) {
  const text = (file === 'START.md' ? start : read(join(root, file))).replace(/\s+/g, ' ');
  if (!text) continue;
  if (!text.includes(relayedYes)) errors.push(`${file} must keep the relayed-yes definition`);
  if (!text.toLowerCase().includes('the desk is the server.')) errors.push(`${file} must keep the statement "the desk is the server"`);
}

// Lookup tools beside the desk: structured results, no writes, exact prices or null.
const lookupContract = 'Lookup contract: each extension tool returns a JSON object, makes no writes, '
  + 'and gives exact prices as `price_cents` and `currency`, or `null`.';
const deskCalls = "Of the desk's tools, call only `offerings`, `availability`, `my_bookings` and `status`.";
const stepFour = start.split(/^## 4\. /m)[1]?.split(/^## /m)[0] ?? '';
if (!stepFour.replace(/\s+/g, ' ').includes(lookupContract)) errors.push('START.md must keep the lookup contract in step 4');
if (!stepFour.replace(/\s+/g, ' ').includes(deskCalls)) errors.push('START.md must keep the desk calls a lookup may make in step 4');
if (!stepFour.includes('"annotations": {"readOnlyHint": True},')) errors.push('START.md step 4 example must declare readOnlyHint');

// The evaluation decides what the business exposes before any tool is planned.
const shortForm = read(join(root, 'survey', 'SKILL.md')).split(/^## Short form\r?$/m)[1]?.split(/^## /m)[0] ?? '';
const evaluation = shortForm.split(/^### Evaluate what to expose\r?$/m)[1] ?? '';
const evaluationParts = ['**Products or services.**', '**Lookups.**', '**Workflows.**', '**What stays with the platform.**'];
if (!evaluationParts.every((part) => evaluation.includes(part))) {
  errors.push('survey/SKILL.md must keep the evaluation of products, lookups, workflows and what stays with the platform');
}

const positioning = 'bookable in chat, with measured completion';
for (const [file, text] of [['START.md', start], ['README.md', read(rootReadme)]]) {
  if (text && !text.replace(/\s+/g, ' ').includes(positioning)) errors.push(`${file} must say "${positioning}"`);
}

for (const name of ['SKILL.md', 'walk.md', 'code.md', 'report.md', 'findings.md']) {
  const file = `survey/${name}`;
  const text = read(join(root, file));
  if (name === 'SKILL.md' && text && !/^## Short form\r?$/m.test(text)) errors.push(`${file} is missing the short form`);
  for (const word of banned) {
    if (new RegExp(`\\b${word}\\b`, 'i').test(text)) errors.push(`${file} names "${word}"; the kit must not prescribe tools`);
  }
}

const systemsFile = 'survey/knowledge/systems.json';
const rawSystems = read(join(root, systemsFile));
let systems;
try {
  systems = JSON.parse(rawSystems);
} catch {
  systems = null;
}
if (!Array.isArray(systems) || systems.length !== 231) errors.push(`${systemsFile} must hold 231 systems`);

const skill = read(join(root, 'office-hours', 'SKILL.md'));
const frontMatter = skill.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/)?.[1] ?? '';
for (const field of ['name', 'description']) {
  if (!new RegExp(`^${field}:[ \t]*\\S`, 'm').test(frontMatter)) errors.push(`office-hours/SKILL.md needs ${field} in its front matter`);
}

const evidenceFile = 'guide/evidence.json';
const chapterNames = ['reachable', 'onboarding'];
const assistants = ['claude', 'chatgpt', 'gemini', 'muse'];
const tableHeader = '| Section | Claude | ChatGPT | Gemini | Muse |';
const tableDivider = '| --- | --- | --- | --- | --- |';
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
function hasKeys(value, keys) {
  return isObject(value) && Object.keys(value).length === keys.length
    && keys.every((key) => Object.hasOwn(value, key));
}

function datedRun(entry) {
  if (typeof entry.date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(entry.date)) return false;
  const date = new Date(entry.date);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === entry.date
    && nonempty(entry.run) && !/[|\r\n]/.test(entry.run);
}

function hasEvidenceFile(file) {
  if (!nonempty(file) || isAbsolute(file)) return false;
  try {
    const directory = join(realpathSync(root), 'guide', 'evidence');
    const prefix = directory + sep;
    const path = resolve(directory, file);
    if (!path.startsWith(prefix)) return false;
    const realPath = realpathSync(path);
    return realPath.startsWith(prefix) && statSync(realPath).isFile();
  } catch {
    return false;
  }
}

function evidenceCell(entry, label) {
  if (hasKeys(entry, ['mark']) && entry.mark === 'not_tried') return 'not_tried';
  if (entry?.mark === 'bench' || entry?.mark === 'observed') {
    const keys = entry.mark === 'observed' ? ['mark', 'date', 'run', 'file'] : ['mark', 'date', 'run'];
    if (!datedRun(entry)) {
      errors.push(`${evidenceFile} ${label}: ${entry.mark} needs a valid date and run`);
    } else if (entry.mark === 'observed' && !hasEvidenceFile(entry.file)) {
      errors.push(`${evidenceFile} ${label}: observed needs an existing evidence file inside guide/evidence`);
    } else if (hasKeys(entry, keys)) {
      return `${entry.mark} (${entry.date}, ${entry.run})`;
    } else {
      errors.push(`${evidenceFile} ${label}: invalid fields for ${entry.mark}`);
    }
  } else {
    errors.push(`${evidenceFile} ${label}: invalid evidence mark`);
  }
  return '';
}

function readEvidence() {
  const raw = read(join(root, evidenceFile));
  try {
    const evidence = JSON.parse(raw);
    if (hasKeys(evidence, ['chapters']) && hasKeys(evidence.chapters, chapterNames)) return evidence.chapters;
    errors.push(`${evidenceFile} must contain reachable and onboarding chapters`);
  } catch {
    if (raw) errors.push(`${evidenceFile} is not valid JSON`);
  }
  return {};
}

function checkChapterEvidence(name, sections) {
  const file = `guide/${name}.md`;
  const text = read(join(root, file));
  if (!isObject(sections) || !Object.keys(sections).length) {
    errors.push(`${evidenceFile} ${name} needs section marks`);
    return;
  }

  const prefix = name === 'reachable' ? 'R' : 'O';
  const sectionId = new RegExp(`^${prefix}[1-9]\\d*$`);
  const expected = [tableHeader, tableDivider];
  for (const [id, marks] of Object.entries(sections)) {
    if (!sectionId.test(id) || !hasKeys(marks, assistants)) {
      errors.push(`${evidenceFile} ${name}.${id} must name a section and have one mark per assistant`);
      continue;
    }
    const cells = assistants.map((assistant) => evidenceCell(marks[assistant], `${name}.${id}.${assistant}`));
    expected.push(`| ${id} | ${cells.join(' | ')} |`);
  }

  const evidencePart = text.split(/^## Evidence[ \t]*\r?$/m);
  const rows = (evidencePart[1] ?? '').split(/^## /m)[0].split(/\r?\n/)
    .map((line) => line.trim()).filter((line) => line.startsWith('|'));
  if (evidencePart.length !== 2 || rows.join('\n') !== expected.join('\n')) {
    errors.push(`${file} evidence table differs from ${evidenceFile}`);
  }
}
const evidence = readEvidence();
for (const chapter of chapterNames) checkChapterEvidence(chapter, evidence[chapter]);

const skippedDirectories = new Set(['node_modules', '__pycache__']);
function* toolkitFiles(directory) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory() && !skippedDirectories.has(entry.name)) yield* toolkitFiles(path);
    else if (entry.isFile()) yield path;
  }
}

const pemHeader = /-----BEGIN [A-Z0-9][A-Z0-9 -]*-----/;
const providerToken = /\b(?:(?:[srp]k_(?:live|test)_|sk-(?:proj-|ant-|svcacct-)?|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|xapp-|npm_|hf_|AIza)[\w-]{8,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b/;
const jwt = /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]*){0,2}(?![A-Za-z0-9_-])/;
const privateProduct = /(?:mcp-server|frontend|backend)[/\\]/i;
const privatePath = /(?:\/Users\/|\/Volumes\/|~\/)/i;
const commitId = /(?:\x60|\bcommit\s+)[0-9a-f]{7,40}\b|\b[0-9a-f]{40}\b/i;
const bareShortCommit = /\b(?=[0-9a-f]{7,39}\b)(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]+\b/i;
// The catalogue generalizes source references. Other files also contain public toolkit paths.
const cataloguePath = /(?:^|[^\w/])(?:\.\.?\/|[\w.-]+\/)+(?:[\w.-]+\.[a-z0-9]+\b|[\w.-]+\/(?![\w.-]))/i;
for (const path of [...toolkitFiles(root), rootReadme]) {
  const file = relative(root, path);
  const name = basename(path);
  if (name === '.env' || name.startsWith('.env.')) errors.push(`${file} is a .env file`);
  const text = read(path);
  if (file.startsWith('guide/')) checkPitfallReferences(file, text);
  const contents = name === 'package-lock.json'
    ? text.replace(/"integrity"\s*:\s*"(?:[^"\\]|\\.)*"/g, '"integrity": ""')
    : text;
  if ([privateProduct, privatePath, commitId].some((pattern) => pattern.test(contents))
    || (file === catalogueFile && [bareShortCommit, cataloguePath].some((pattern) => pattern.test(contents)))) {
    errors.push(`${file} names a private product, commit id or path`);
  }
  if (disallowedEmails(contents).length) errors.push(`${file} contains an email outside example.com and example.test`);
  if (/\branks? (?:higher|better)\b|\b(?:better|higher) ranking\b|\boutrank/i.test(contents.replace(/\s+/g, ' '))) {
    errors.push(`${file} makes a ranking claim; say "${positioning}"`);
  }
  if (pemHeader.test(contents)) errors.push(`${file} contains a PEM key or certificate header`);
  if (providerToken.test(contents) || jwt.test(contents)) errors.push(`${file} contains a token-shaped string`);
}

if (errors.length) {
  for (const e of errors) console.error(`FAIL ${e}`);
  process.exit(1);
}
console.log(`kit ok: ${ruleIds.length} rules, ${scenarioIds.length} scenarios, ${cIds.length} lifecycle scenarios`);
