// Design hillclimb judge: grades every screenshot of a version against rubric.md and writes results.jsonl + summary.json.
// node grade.mjs <flowDir> <version> [--reps 2] [--split train|test|all] [--jobs 4] [--judge auto|gemproxy|claude|codex] [--model <id>]
//   flowDir/context.txt   product context + deliberate brand choices (+ platform)
//   flowDir/cases.json    [{ id, split: "train"|"test", purpose, platform? }]
//   flowDir/<version>/shots/<id>.png
// Judges: gemproxy (local http://127.0.0.1:48765, default gemini-4-carbon), Claude Code (`claude -p`, default Opus), or Codex (`codex exec -i`).
// Resumable: rows already in results.jsonl are skipped.
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const here = path.dirname(fileURLToPath(import.meta.url));
export const H = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'h7', 'h8', 'h9', 'h10'];
export const C = ['c_hierarchy', 'c_one_primary', 'c_spacing', 'c_alignment', 'c_type', 'c_targets', 'c_contrast', 'c_copy', 'c_density', 'c_states', 'c_platform', 'c_no_slop'];
export const GEMPROXY_URL = 'http://127.0.0.1:48765';
const SEVERITIES = new Set(['P0', 'P1', 'P2', 'P3']);

export const SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['heuristics', 'checklist', 'overall', 'issues', 'explanation'],
  properties: {
    heuristics: { type: 'object', additionalProperties: false, required: H, properties: Object.fromEntries(H.map(h => [h, { type: 'integer', minimum: 0, maximum: 4 }])) },
    checklist: { type: 'object', additionalProperties: false, required: C, properties: Object.fromEntries(C.map(c => [c, { type: 'boolean' }])) },
    overall: { type: 'integer', minimum: 1, maximum: 10 },
    issues: { type: 'array', maxItems: 3, items: { type: 'object', additionalProperties: false, required: ['severity', 'element', 'fix'],
      properties: { severity: { type: 'string', enum: ['P0', 'P1', 'P2', 'P3'] }, element: { type: 'string' }, fix: { type: 'string' } } } },
    explanation: { type: 'string' },
  },
};

export const ask = (c, context) =>
  `Product: ${context}\n\n${c.platform ? `Platform: ${c.platform}\n\n` : ''}This screen: ${c.purpose}\n\nGrade the screenshot.`;

export function readJsonl(file) {
  if (!fs.existsSync(file)) return [];
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/).map(l => l.trim()).filter(Boolean);
  const byKey = new Map();
  for (let i = 0; i < lines.length; i++) {
    try {
      const row = JSON.parse(lines[i]);
      const key = row?.case_id !== undefined && row?.rep !== undefined ? `${row.case_id}#${row.rep}` : `#${i}`;
      if (!byKey.has(key)) byKey.set(key, row);
    } catch (e) {
      if (i === lines.length - 1) continue; // ignore crash-truncated trailing line on resume
      throw e;
    }
  }
  return [...byKey.values()];
}

export function buildGemproxyRequest(c, context, rubric, pngBase64, model = 'gemini-4-carbon', baseUrl = GEMPROXY_URL) {
  const url = `${baseUrl.replace(/\/+$/, '')}/v1beta/models/${encodeURIComponent(model)}:generateContent`;
  const systemText = `${rubric}\n\nReturn ONLY a single raw JSON object (no markdown fences, no extra prose) strictly matching this JSON Schema:\n${JSON.stringify(SCHEMA)}`;
  const body = {
    systemInstruction: { parts: [{ text: systemText }] },
    contents: [{
      role: 'user',
      parts: [
        { text: ask(c, context) },
        { inlineData: { mimeType: 'image/png', data: pngBase64 } },
      ],
    }],
  };
  return { url, body };
}

export function validateGrade(g) {
  if (!g || typeof g !== 'object' || Array.isArray(g)) throw new Error('Grade output must be a JSON object');
  if (Object.keys(g).length !== 5) throw new Error('Unexpected top-level keys in grade object');
  if (!g.heuristics || typeof g.heuristics !== 'object' || Array.isArray(g.heuristics)) throw new Error('Missing heuristics object');
  if (Object.keys(g.heuristics).length !== H.length) throw new Error('Unexpected keys in heuristics');
  for (const h of H) {
    const v = g.heuristics[h];
    if (!Number.isInteger(v) || v < 0 || v > 4) throw new Error(`Invalid heuristic ${h}: ${v}`);
  }
  if (!g.checklist || typeof g.checklist !== 'object' || Array.isArray(g.checklist)) throw new Error('Missing checklist object');
  if (Object.keys(g.checklist).length !== C.length) throw new Error('Unexpected keys in checklist');
  for (const c of C) {
    if (typeof g.checklist[c] !== 'boolean') throw new Error(`Invalid checklist ${c}: ${g.checklist[c]}`);
  }
  if (!Number.isInteger(g.overall) || g.overall < 1 || g.overall > 10) throw new Error(`Invalid overall: ${g.overall}`);
  if (!Array.isArray(g.issues) || g.issues.length > 3) throw new Error('Invalid issues array');
  for (const issue of g.issues) {
    if (!issue || typeof issue !== 'object' || Array.isArray(issue) || Object.keys(issue).length !== 3 ||
        !SEVERITIES.has(issue.severity) || typeof issue.element !== 'string' || !issue.element.trim() ||
        typeof issue.fix !== 'string' || !issue.fix.trim()) {
      throw new Error(`Invalid issue item: ${JSON.stringify(issue)}`);
    }
  }
  if (typeof g.explanation !== 'string' || !g.explanation.trim()) throw new Error('Invalid explanation');
  return g;
}

export function extractJsonObject(text) {
  const raw = String(text || '').trim();
  if (!raw) throw new Error('Empty model response');
  const fenced = raw.match(/```(?:json)?\s*(\{[\s\S]*\})\s*```/i);
  if (fenced) {
    try { return JSON.parse(fenced[1]); } catch {}
  }
  for (let end = raw.lastIndexOf('}'); end > 0; end = raw.lastIndexOf('}', end - 1)) {
    for (let start = raw.indexOf('{'); start !== -1 && start < end; start = raw.indexOf('{', start + 1)) {
      try { return JSON.parse(raw.slice(start, end + 1)); } catch {}
    }
  }
  throw new Error(`No valid JSON object found in response: ${raw.slice(0, 200)}`);
}

export function parseGemproxyResponse(payload) {
  const cand = payload?.candidates?.[0];
  const parts = cand?.content?.parts;
  if (!Array.isArray(parts) || !parts.length) {
    const reason = cand?.finishReason || payload?.promptFeedback?.blockReason || 'empty candidates';
    throw new Error(`Unexpected gemproxy payload (${reason}): ${JSON.stringify(payload).slice(0, 300)}`);
  }
  const text = parts.filter(p => !p?.thought && typeof p?.text === 'string').map(p => p.text).join('').trim();
  if (!text) {
    const reason = cand?.finishReason || payload?.promptFeedback?.blockReason || 'no non-thought text';
    throw new Error(`gemproxy returned no output (${reason})`);
  }
  return validateGrade(extractJsonObject(text));
}

export async function isGemproxyReady(baseUrl = GEMPROXY_URL, timeoutMs = 8000) {
  try {
    const res = await fetch(`${baseUrl.replace(/\/+$/, '')}/health`, { signal: AbortSignal.timeout(timeoutMs) });
    if (!res.ok) return false;
    const data = await res.json();
    return data?.status === 'ready';
  } catch {
    return false;
  }
}

// One number to climb: Nielsen, checklist and the overall verdict count equally (0-100).
export function score(g) {
  const nielsen = H.reduce((s, h) => s + g.heuristics[h], 0);
  const checklist = C.filter(c => g.checklist[c]).length / C.length;
  return { ux: Math.round((nielsen / 40 + checklist + g.overall / 10) / 3 * 1000) / 10, nielsen, checklist: Math.round(checklist * 1000) / 10, overall: g.overall };
}

export async function judgeGemproxy(c, png, { context, rubric, model = 'gemini-4-carbon', baseUrl = GEMPROXY_URL, timeoutMs = 300_000 }) {
  const pngBase64 = fs.readFileSync(png).toString('base64');
  const { url, body } = buildGemproxyRequest(c, context, rubric, pngBase64, model, baseUrl);
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    throw new Error(`gemproxy HTTP ${res.status}: ${errText.slice(0, 300)}`);
  }
  const payload = await res.json();
  return { g: parseGemproxyResponse(payload), cost: 0 };
}

function resolveCmd(cmd) {
  try {
    const out = execFileSync(process.platform === 'win32' ? 'where.exe' : 'which', [cmd], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
    const paths = out.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    if (!paths.length) return null;
    return process.platform === 'win32'
      ? (paths.find(p => /\.(exe|com)$/i.test(p)) || paths.find(p => /\.(cmd|bat)$/i.test(p)) || paths[0])
      : paths[0];
  } catch {
    return null;
  }
}

function quoteCmdArg(a) {
  return `"${String(a).replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, '$1$1')}"`;
}

function die(msg) {
  console.error(msg);
  process.exit(1);
}

async function main() {
  const USAGE = 'usage: node grade.mjs <flowDir> <version> [--reps 2] [--split all|train|test] [--jobs 4] [--judge auto|gemproxy|claude|codex] [--model id]';
  let parsed;
  try {
    parsed = parseArgs({
      args: process.argv.slice(2),
      allowPositionals: true,
      strict: true,
      options: {
        reps: { type: 'string', default: '2' },
        split: { type: 'string', default: 'all' },
        jobs: { type: 'string', default: '4' },
        judge: { type: 'string', default: 'auto' },
        model: { type: 'string' },
      },
    });
  } catch (e) {
    die(`${e.message}\n${USAGE}`);
  }
  const [flow, version] = parsed.positionals;
  if (!flow || !version) die(USAGE);
  const REPS = Number(parsed.values.reps), JOBS = Number(parsed.values.jobs), SPLIT = parsed.values.split;
  if (!Number.isInteger(REPS) || REPS < 1) die(`Invalid --reps: ${parsed.values.reps}`);
  if (!Number.isInteger(JOBS) || JOBS < 1) die(`Invalid --jobs: ${parsed.values.jobs}`);
  if (!['all', 'train', 'test'].includes(SPLIT)) die(`Invalid --split: ${SPLIT}`);

  let JUDGE = parsed.values.judge;
  let cmdPath = null;
  if (JUDGE === 'auto') {
    if (await isGemproxyReady()) JUDGE = 'gemproxy';
    else if ((cmdPath = resolveCmd('claude'))) JUDGE = 'claude';
    else if ((cmdPath = resolveCmd('codex'))) JUDGE = 'codex';
    else die('Need gemproxy (http://127.0.0.1:48765/health ready), Claude Code (`claude`), or Codex (`codex`) on PATH.');
  } else if (JUDGE === 'gemproxy') {
    if (!(await isGemproxyReady())) die(`gemproxy not ready at ${GEMPROXY_URL}/health`);
  } else if (JUDGE === 'claude' || JUDGE === 'codex') {
    cmdPath = resolveCmd(JUDGE);
    if (!cmdPath) die(`Judge binary not found on PATH: ${JUDGE}`);
  } else {
    die(`Invalid --judge: ${JUDGE}`);
  }

  const defaultModel = JUDGE === 'gemproxy' ? 'gemini-4-carbon' : JUDGE === 'claude' ? 'claude-opus-5-5' : '';
  const MODEL = parsed.values.model?.trim() || defaultModel;

  const ctxPath = path.join(flow, 'context.txt');
  const casesPath = path.join(flow, 'cases.json');
  if (!fs.existsSync(ctxPath)) die(`Missing ${ctxPath}`);
  if (!fs.existsSync(casesPath)) die(`Missing ${casesPath}`);
  const dir = path.join(flow, version);
  const CONTEXT = fs.readFileSync(ctxPath, 'utf8').trim();
  const CASES = JSON.parse(fs.readFileSync(casesPath, 'utf8'));
  if (!Array.isArray(CASES) || !CASES.length) die(`Invalid ${casesPath}: expected non-empty array`);
  const seenIds = new Set();
  for (const c of CASES) {
    if (!c || typeof c.id !== 'string' || !c.id.trim()) die(`Invalid case in ${casesPath}: missing string id`);
    if (seenIds.has(c.id)) die(`Duplicate case id in ${casesPath}: ${c.id}`);
    seenIds.add(c.id);
    if (c.split !== 'train' && c.split !== 'test') die(`Invalid split for case ${c.id}: ${c.split}`);
    if (typeof c.purpose !== 'string' || !c.purpose.trim()) die(`Missing purpose for case ${c.id}`);
  }
  const RUBRIC = fs.readFileSync(path.join(here, 'rubric.md'), 'utf8');

  let cwd = null;
  if (JUDGE === 'claude' || JUDGE === 'codex') {
    cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'design-judge-'));
    fs.writeFileSync(path.join(cwd, 'system.txt'), RUBRIC);
    fs.writeFileSync(path.join(cwd, 'schema.json'), JSON.stringify(SCHEMA));
  }

  function run(binPath, argv, input, timeoutMs = 300_000) {
    return new Promise((resolve, reject) => {
      const isWinCmd = process.platform === 'win32' && /\.(cmd|bat)$/i.test(binPath);
      const child = isWinCmd
        ? spawn(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', `"${[binPath, ...argv].map(quoteCmdArg).join(' ')}"`], { cwd, windowsHide: true, windowsVerbatimArguments: true })
        : spawn(binPath, argv, { cwd, windowsHide: true });
      let out = '', err = '', timedOut = false;
      const timer = setTimeout(() => {
        timedOut = true;
        if (process.platform === 'win32' && child.pid) {
          try { execFileSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' }); } catch {}
        }
        child.kill();
      }, timeoutMs);
      child.stdout.on('data', d => out += d);
      child.stderr.on('data', d => err += d);
      child.on('error', e => { clearTimeout(timer); reject(e); });
      child.on('close', () => {
        clearTimeout(timer);
        if (timedOut) reject(new Error(`Timed out after ${timeoutMs / 1000}s`));
        else resolve({ out, err });
      });
      child.stdin.on('error', () => {});
      child.stdin.end(input);
    });
  }

  async function judgeClaude(c, png) {
    const msg = { type: 'user', message: { role: 'user', content: [
      { type: 'text', text: ask(c, CONTEXT) },
      { type: 'image', source: { type: 'base64', media_type: 'image/png', data: fs.readFileSync(png).toString('base64') } },
    ] } };
    const { out, err } = await run(cmdPath, ['-p', '--model', MODEL, '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
      '--json-schema', JSON.stringify(SCHEMA), '--tools', '', '--strict-mcp-config', '--no-session-persistence', '--disable-slash-commands',
      '--settings', '{"disableAllHooks":true}', '--system-prompt-file', path.join(cwd, 'system.txt'), '--max-turns', '3'], JSON.stringify(msg) + '\n');
    const r = out.split(/\r?\n/).map(l => { try { return JSON.parse(l); } catch { return null; } }).find(j => j?.type === 'result');
    if (!r || r.is_error || !r.structured_output) throw new Error((r?.result || err || out).slice(0, 300));
    return { g: validateGrade(r.structured_output), cost: +r.total_cost_usd || 0 };
  }

  async function judgeCodex(c, png) {
    const safeId = String(c.id).replace(/[^a-zA-Z0-9_-]/g, '_');
    const outFile = path.join(cwd, `out-${safeId}-${Math.random().toString(36).slice(2)}.json`);
    const argv = ['exec', '--skip-git-repo-check', '--ephemeral', '-s', 'read-only', '-C', cwd, '-i', path.resolve(png),
      '--output-schema', path.join(cwd, 'schema.json'), '-o', outFile, ...(MODEL ? ['-m', MODEL] : []), '-'];
    const { out, err } = await run(cmdPath, argv, `${RUBRIC}\n\n---\n\n${ask(c, CONTEXT)}\nAnswer only with the JSON object.`);
    const text = fs.existsSync(outFile) ? fs.readFileSync(outFile, 'utf8').trim() : '';
    if (!text) throw new Error((err || out || 'codex produced no output').trim().slice(-300));
    return { g: validateGrade(extractJsonObject(text)), cost: 0 };
  }

  const runJudge = JUDGE === 'gemproxy'
    ? (c, png) => judgeGemproxy(c, png, { context: CONTEXT, rubric: RUBRIC, model: MODEL })
    : JUDGE === 'claude' ? judgeClaude : judgeCodex;

  const resFile = path.join(dir, 'results.jsonl');
  const existing = readJsonl(resFile);
  if (fs.existsSync(resFile)) {
    fs.writeFileSync(resFile, existing.length ? existing.map(r => JSON.stringify(r)).join('\n') + '\n' : '');
  }
  const done = new Set(existing.map(j => `${j.case_id}#${j.rep}`));
  const todo = CASES.filter(c => SPLIT === 'all' || c.split === SPLIT)
    .flatMap(c => [...Array(REPS).keys()].map(rep => ({ c, rep }))).filter(({ c, rep }) => !done.has(`${c.id}#${rep}`));
  const todoCount = todo.length;
  console.log(`${todoCount} gradings to run · judge ${JUDGE}${MODEL ? ' ' + MODEL : ''}`);

  let spent = 0, ok = 0, failed = 0, missing = 0, dirCreated = false;
  async function worker() {
    for (let job; (job = todo.shift());) {
      const { c, rep } = job;
      const png = path.join(dir, 'shots', `${c.id}.png`);
      if (!fs.existsSync(png)) { missing++; console.error(`${c.id} MISSING ${png}`); continue; }
      const t0 = Date.now();
      try {
        const { g, cost } = await runJudge(c, png);
        spent += cost;
        const s = score(g);
        const failedChecks = C.filter(k => !g.checklist[k]).join(', ') || 'none';
        const issues = g.issues.map(i => `[${i.severity}] ${i.element}: ${i.fix}`).join('\n');
        if (!dirCreated) { fs.mkdirSync(dir, { recursive: true }); dirCreated = true; }
        fs.appendFileSync(resFile, JSON.stringify({ case_id: c.id, split: c.split, rep, scores: s, model: MODEL || JUDGE,
          explanation: { ux: `${g.explanation}\n\nFailed checks: ${failedChecks}\n${issues}` }, raw: g,
          perf: { cost_usd: cost, latency_s: (Date.now() - t0) / 1000 } }) + '\n');
        ok++;
        console.log(`${c.id}#${rep} ux=${s.ux} nielsen=${s.nielsen}/40 checks=${s.checklist}% overall=${s.overall}${spent ? `  ($${spent.toFixed(2)})` : ''}`);
      } catch (e) {
        failed++;
        const detail = e?.cause?.message ? `${e.message} (${e.cause.message})` : e.message;
        console.error(`${c.id}#${rep} FAILED ${detail}`);
      }
    }
  }
  try {
    await Promise.all([...Array(JOBS)].map(worker));
  } finally {
    if (cwd) fs.rmSync(cwd, { recursive: true, force: true });
  }

  const rows = readJsonl(resFile);
  if (rows.length) {
    const mean = (xs) => Math.round(xs.reduce((a, b) => a + b, 0) / xs.length * 10) / 10;
    const summary = {};
    for (const sp of ['train', 'test']) {
      const byCase = new Map();
      for (const x of rows.filter(r => r.split === sp)) {
        if (!byCase.has(x.case_id)) byCase.set(x.case_id, []);
        byCase.get(x.case_id).push(x.scores);
      }
      if (byCase.size) {
        const cases = [...byCase.values()];
        const caseMean = (k) => mean(cases.map(rs => rs.reduce((a, r) => a + r[k], 0) / rs.length));
        summary[sp] = { n: rows.filter(r => r.split === sp).length, ux: caseMean('ux'), nielsen: caseMean('nielsen'), checklist: caseMean('checklist'), overall: caseMean('overall') };
      }
    }
    summary.cost_usd = Math.round(rows.reduce((a, x) => a + (x.perf?.cost_usd || 0), 0) * 100) / 100;
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, 'summary.json'), JSON.stringify(summary, null, 2));
    console.log(JSON.stringify(summary));
  }
  if (failed > 0 || missing > 0 || (todoCount > 0 && ok === 0)) process.exitCode = 1;
}

const isMain = (() => {
  if (!process.argv[1]) return false;
  try { return fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url)); }
  catch { return path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url)); }
})();
if (isMain) await main();
