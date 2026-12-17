// Round report: scores per version, per-screen before/after, noise floor, and what to fix next (train only).
// node compare.mjs <flowDir> [--issues|--no-issues]
import fs from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { C, readJsonl } from './grade.mjs';

const USAGE = 'usage: node compare.mjs <flowDir> [--issues|--no-issues]';
let parsed;
try {
  parsed = parseArgs({
    args: process.argv.slice(2),
    allowPositionals: true,
    strict: true,
    options: {
      issues: { type: 'boolean', default: true },
      'no-issues': { type: 'boolean', default: false },
    },
  });
} catch (e) {
  console.error(`${e.message}\n${USAGE}`);
  process.exit(1);
}

const [flow] = parsed.positionals;
if (!flow || !fs.existsSync(flow)) { console.error(flow ? `Missing flow directory: ${flow}` : USAGE); process.exit(1); }
const showIssues = !parsed.values['no-issues'] && parsed.values.issues;

const versions = fs.readdirSync(flow).filter(v => /^v\d+$/.test(v) && fs.existsSync(path.join(flow, v, 'results.jsonl')))
  .sort((a, b) => +a.slice(1) - +b.slice(1));
if (!versions.length) { console.log('no graded versions yet'); process.exit(0); }

const byVer = new Map(versions.map(v => [v, readJsonl(path.join(flow, v, 'results.jsonl'))]));
const avg = xs => xs.reduce((a, b) => a + b, 0) / xs.length;
const byCase = rows => {
  const o = {};
  rows.forEach(r => (o[r.case_id] ??= { split: r.split, ux: [] }).ux.push(r.scores.ux));
  return o;
};
const splitMean = (rows, sp) => {
  const cases = Object.values(byCase(rows.filter(r => r.split === sp)));
  return cases.length ? avg(cases.map(c => avg(c.ux))).toFixed(1).padStart(5) : '    -';
};

console.log('version  train   test');
for (const v of versions) {
  const r = byVer.get(v);
  console.log(`${v.padEnd(8)} ${splitMean(r, 'train')}  ${splitMean(r, 'test')}`);
}

const last = versions.at(-1), prev = versions.at(-2);
const lastRows = byVer.get(last);
const L = byCase(lastRows), P = prev ? byCase(byVer.get(prev)) : {};
const allDiffs = Object.values(L).filter(c => c.ux.length >= 2).map(c => Math.abs(c.ux[0] - c.ux[1]));
const testDiffs = Object.values(L).filter(c => c.split === 'test' && c.ux.length >= 2).map(c => Math.abs(c.ux[0] - c.ux[1]));
if (allDiffs.length) {
  const nSplit = testDiffs.length || allDiffs.length;
  const label = testDiffs.length ? 'test split' : 'split';
  const splitNoise = avg(allDiffs) / Math.sqrt(nSplit);
  console.log(`\nnoise floor: ±${splitNoise.toFixed(1)} (${label} mean, n=${nSplit})  ·  per-screen mean |rep A - rep B|=${avg(allDiffs).toFixed(1)}`);
}

console.log(`\nper screen ${prev ? prev + ' -> ' : ''}${last}`);
for (const [id, c] of Object.entries(L).sort(([a], [b]) => a.localeCompare(b))) {
  console.log(`  ${c.split.padEnd(5)} ${id.padEnd(24)} ${P[id] ? avg(P[id].ux).toFixed(1) + ' -> ' : ''}${avg(c.ux).toFixed(1)}`);
}

const train = lastRows.filter(r => r.split === 'train');
const fails = {};
train.forEach(r => {
  for (const k of C) if (!r.raw?.checklist?.[k]) fails[k] = (fails[k] || 0) + 1;
});
console.log(`\nfailed checks on train (of ${train.length}): ` + (Object.entries(fails).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} ${n}`).join(', ') || 'none'));

if (showIssues && train.length) {
  const rank = { P0: 0, P1: 1, P2: 2, P3: 3 };
  const byTrainCase = new Map();
  for (const r of train) {
    if (!byTrainCase.has(r.case_id)) byTrainCase.set(r.case_id, []);
    byTrainCase.get(r.case_id).push(...(r.raw?.issues || []));
  }
  console.log('\ntop issues (train only, never study test):');
  for (const [id, list] of [...byTrainCase.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    const seen = new Set();
    const deduped = list.filter(i => {
      const key = `${i.severity}|${i.element}|${i.fix}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }).sort((a, b) => (rank[a.severity] ?? 9) - (rank[b.severity] ?? 9));
    console.log(`## ${id}`);
    deduped.forEach(i => console.log(`  [${i.severity}] ${i.element} -> ${i.fix}`));
  }
}
