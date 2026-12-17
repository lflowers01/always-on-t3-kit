// Unit + optional live smoke test for grade.mjs and compare.mjs (stdlib node:test, zero dependencies).
// Run unit tests: node --test grade.test.mjs
// Run unit + live gemproxy smoke test: RUN_LIVE_SMOKE=1 node --test grade.test.mjs
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { H, C, buildGemproxyRequest, extractJsonObject, parseGemproxyResponse, readJsonl, validateGrade, score, isGemproxyReady } from './grade.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const PNG_1X1 = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

const SAMPLE_GRADE = {
  heuristics: Object.fromEntries(H.map((h, i) => [h, i < 5 ? 3 : 2])),
  checklist: Object.fromEntries(C.map((c, i) => [c, i % 2 === 0])),
  overall: 7,
  issues: [{ severity: 'P1', element: 'Header CTA', fix: 'Increase contrast to at least 4.5:1.' }],
  explanation: 'Clear layout with minor contrast and hierarchy gaps.',
};

test('buildGemproxyRequest builds v1beta generateContent payload with inline PNG', () => {
  const { url, body } = buildGemproxyRequest(
    { id: 'home', split: 'train', purpose: 'Landing page', platform: 'Web desktop 1440x900' },
    'Test app context.',
    'Rubric text.',
    'QUJD',
    'gemini-4-carbon',
  );
  assert.equal(url, 'http://127.0.0.1:48765/v1beta/models/gemini-4-carbon:generateContent');
  assert.match(body.systemInstruction.parts[0].text, /Rubric text\./);
  assert.match(body.contents[0].parts[0].text, /Platform: Web desktop 1440x900/);
  assert.deepEqual(body.contents[0].parts[1], { inlineData: { mimeType: 'image/png', data: 'QUJD' } });
});

test('parseGemproxyResponse skips thought parts, parses fenced JSON, and rejects thought-only output', () => {
  const payload = {
    candidates: [{
      content: {
        parts: [
          { thought: true, text: 'thinking about {not valid json}' },
          { text: '\u0060\u0060\u0060json\n' + JSON.stringify(SAMPLE_GRADE) + '\n\u0060\u0060\u0060' },
        ],
      },
    }],
  };
  const g = parseGemproxyResponse(payload);
  assert.equal(g.overall, 7);
  assert.equal(g.issues.length, 1);
  const s = score(g);
  assert.equal(s.nielsen, 25);
  assert.equal(s.checklist, 50);
  assert.equal(s.ux, 60.8);

  assert.throws(() => parseGemproxyResponse({
    candidates: [{ finishReason: 'MAX_TOKENS', content: { parts: [{ thought: true, text: JSON.stringify(SAMPLE_GRADE) }] } }],
  }), /MAX_TOKENS/);
});

test('validateGrade rejects malformed heuristic, checklist, extra keys, and blank issue fields', () => {
  assert.throws(() => validateGrade({ ...SAMPLE_GRADE, overall: 11 }), /Invalid overall/);
  assert.throws(() => validateGrade({ ...SAMPLE_GRADE, extra: 1 }), /Unexpected top-level keys/);
  assert.throws(() => validateGrade({ ...SAMPLE_GRADE, checklist: { ...SAMPLE_GRADE.checklist, c_no_slop: 'yes' } }), /Invalid checklist c_no_slop/);
  assert.throws(() => validateGrade({ ...SAMPLE_GRADE, checklist: { ...SAMPLE_GRADE.checklist, c_extra: false } }), /Unexpected keys in checklist/);
  assert.throws(() => validateGrade({ ...SAMPLE_GRADE, heuristics: { ...SAMPLE_GRADE.heuristics, h11: 3 } }), /Unexpected keys in heuristics/);
  assert.throws(() => validateGrade({ ...SAMPLE_GRADE, issues: [{ severity: 'P1', element: ' ', fix: 'Fix it' }] }), /Invalid issue item/);
});

test('extractJsonObject handles inner backticks, preamble braces, and trailing braces', () => {
  const withTicks = {
    ...SAMPLE_GRADE,
    issues: [{ severity: 'P2', element: 'Code block', fix: 'Avoid rendering raw \u0060\u0060\u0060html\u0060\u0060\u0060 tags in help copy.' }],
  };
  const rawJson = JSON.stringify(withTicks);
  assert.deepEqual(extractJsonObject(rawJson), withTicks);
  assert.deepEqual(extractJsonObject('Grading {home}:\n\u0060\u0060\u0060json\n' + rawJson + '\n\u0060\u0060\u0060'), withTicks);
  assert.deepEqual(extractJsonObject('Notes {draft} -> ' + rawJson + '\nSee {nav}'), withTicks);
});

test('readJsonl drops crash-truncated tail and deduplicates case_id#rep', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dh-jsonl-'));
  try {
    const f = path.join(tmp, 'results.jsonl');
    fs.writeFileSync(f, '{"case_id":"home","rep":0,"v":1}\r\n{"case_id":"home","rep":0,"v":2}\r\n{"case_id":"broken","rep":');
    const rows = readJsonl(f);
    assert.equal(rows.length, 1);
    assert.equal(rows[0].v, 1);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('isGemproxyReady returns true only on HTTP 200 status=ready', async () => {
  let mode = 'ready';
  const srv = http.createServer((req, res) => {
    if (mode === 'ready') {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ status: 'ready' }));
    } else if (mode === 'signed_out') {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ status: 'signed_out' }));
    } else {
      res.writeHead(500);
      res.end('err');
    }
  });
  await new Promise(resolve => srv.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${srv.address().port}`;
  try {
    assert.equal(await isGemproxyReady(base, 2000), true);
    mode = 'signed_out';
    assert.equal(await isGemproxyReady(base, 2000), false);
    mode = 'error';
    assert.equal(await isGemproxyReady(base, 2000), false);
  } finally {
    await new Promise(resolve => srv.close(resolve));
  }
});

test('compare.mjs prints split scores, noise floor, and train-only issues across reps', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dh-cmp-'));
  try {
    fs.mkdirSync(path.join(tmp, 'v0'), { recursive: true });
    const mkRow = (case_id, split, rep, ux, issueFix) => JSON.stringify({
      case_id, split, rep, scores: { ux, nielsen: 25, checklist: 50, overall: 7 },
      raw: { ...SAMPLE_GRADE, issues: [{ severity: 'P1', element: `${case_id}-el`, fix: issueFix }] },
    });
    const jsonl = [
      mkRow('home', 'train', 0, 60.0, 'Fix train rep 0'),
      mkRow('home', 'train', 1, 64.0, 'Fix train rep 1'),
      mkRow('checkout', 'test', 0, 70.0, 'SECRET_TEST_ISSUE'),
      mkRow('checkout', 'test', 1, 72.0, 'SECRET_TEST_ISSUE'),
    ].join('\r\n') + '\r\n\r\n';
    fs.writeFileSync(path.join(tmp, 'v0', 'results.jsonl'), jsonl);
    const out = execFileSync(process.execPath, [path.join(here, 'compare.mjs'), tmp], { encoding: 'utf8' });
    assert.match(out, /v0\s+62\.0\s+71\.0/);
    assert.match(out, /noise floor:.*test split mean, n=1/);
    assert.match(out, /Fix train rep 0/);
    assert.match(out, /Fix train rep 1/);
    assert.doesNotMatch(out, /SECRET_TEST_ISSUE/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('live 1-screenshot gemproxy grading + compare.mjs smoke test', { skip: !process.env.RUN_LIVE_SMOKE, timeout: 300_000 }, async () => {
  assert.ok(await isGemproxyReady(), 'gemproxy health check must be ready');
  const envPng = process.env.SMOKE_TEST_PNG || process.env.SMOKE_PNG;
  const shotSrc = envPng && fs.existsSync(envPng) ? envPng : null;

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dh-smoke-'));
  try {
    const shotsDir = path.join(tmp, 'v0', 'shots');
    fs.mkdirSync(shotsDir, { recursive: true });
    if (shotSrc) fs.copyFileSync(shotSrc, path.join(shotsDir, 'httpbin.png'));
    else fs.writeFileSync(path.join(shotsDir, 'httpbin.png'), PNG_1X1);
    fs.writeFileSync(path.join(tmp, 'context.txt'), 'Simple HTTP request inspection web page for developers.');
    fs.writeFileSync(path.join(tmp, 'cases.json'), JSON.stringify([
      { id: 'httpbin', split: 'train', purpose: 'Show request metadata and basic HTTP endpoints', platform: 'Web desktop' },
    ]));

    const gradeOut = execFileSync(process.execPath, [path.join(here, 'grade.mjs'), tmp, 'v0', '--reps', '1', '--jobs', '1', '--judge', 'auto'], { encoding: 'utf8', timeout: 240_000 });
    assert.match(gradeOut, /judge gemproxy gemini-4-carbon/);
    assert.match(gradeOut, /httpbin#0 ux=/);

    const resultsPath = path.join(tmp, 'v0', 'results.jsonl');
    assert.ok(fs.existsSync(resultsPath), 'results.jsonl must exist');
    const rows = fs.readFileSync(resultsPath, 'utf8').trim().split(/\r?\n/).map(l => JSON.parse(l));
    assert.equal(rows.length, 1);
    assert.equal(rows[0].model, 'gemini-4-carbon');

    const compareOut = execFileSync(process.execPath, [path.join(here, 'compare.mjs'), tmp], { encoding: 'utf8' });
    assert.match(compareOut, /v0\s+\d+\.\d/);
    assert.match(compareOut, /## httpbin/);
    console.log('--- LIVE GRADE OUTPUT ---\n' + gradeOut.trim());
    console.log('--- LIVE COMPARE OUTPUT ---\n' + compareOut.trim());
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
