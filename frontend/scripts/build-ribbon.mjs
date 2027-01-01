import fs from 'node:fs';
import path from 'node:path';

const frontendDir = path.resolve(import.meta.dirname, '..');
const repoRoot = path.resolve(frontendDir, '..');

const transcriptPath = path.join(repoRoot, 'backend/tests/fixtures/transcript_sore_throat.txt');
const finalizePath = path.join(repoRoot, 'backend/tests/fixtures/finalize_response.json');
const evalRealPath = path.join(repoRoot, 'backend/evals/real_run_2026-12-30.json');

const outJsonPath = path.join(frontendDir, 'public/data/ribbon.json');
const outSvgPath = path.join(frontendDir, 'public/ribbon-poster.svg');

const rawTranscript = fs.readFileSync(transcriptPath, 'utf8').trim();
const finalize = JSON.parse(fs.readFileSync(finalizePath, 'utf8'));
const realEval = JSON.parse(fs.readFileSync(evalRealPath, 'utf8'));

// Build deterministic word timings (~90.0s total) from the synthetic transcript fixture
const rawWords = [];
for (const line of rawTranscript.split(/\r?\n/)) {
  const colonIdx = line.indexOf(':');
  if (colonIdx === -1) continue;
  const speaker = line.slice(0, colonIdx).trim();
  const text = line.slice(colonIdx + 1).trim();
  const tokens = text.split(/\s+/).filter(Boolean);
  tokens.forEach((w, idx) => {
    const cleanLen = w.replace(/[^a-zA-Z0-9]/g, '').length || 1;
    const baseDur = 0.16 + cleanLen * 0.032;
    const punctPause = /[.?!]$/.test(w) ? 0.34 : /[,—;]$/.test(w) ? 0.14 : 0;
    const turnPause = idx === tokens.length - 1 ? 0.45 : 0.04;
    rawWords.push({ w, speaker, dur: baseDur, gap: punctPause + turnPause });
  });
}

const unscaledTotal = rawWords.reduce((sum, item) => sum + item.dur + item.gap, 0);
const targetSeconds = 90.0;
const scale = targetSeconds / unscaledTotal;

let cursor = 0;
const words = rawWords.map((item) => {
  const start = Number(cursor.toFixed(3));
  const end = Number((cursor + item.dur * scale).toFixed(3));
  cursor += (item.dur + item.gap) * scale;
  return { w: item.w, start, end, speaker: item.speaker };
});

// Include a real, compact FHIR R4 bundle excerpt (Encounter + first Condition) for Section 4
const realEntries = finalize.fhir_bundle?.entry || [];
const fhirExcerpt = {
  resourceType: finalize.fhir_bundle?.resourceType || 'Bundle',
  type: finalize.fhir_bundle?.type || 'transaction',
  timestamp: finalize.fhir_bundle?.timestamp,
  identifier: finalize.fhir_bundle?.identifier,
  entry: realEntries.slice(0, 2),
};

const ribbonData = {
  meta: {
    session_id: finalize.session_id,
    duration_seconds: Number(words[words.length - 1].end.toFixed(2)),
    word_count: words.length,
    source: 'backend/tests/fixtures/transcript_sore_throat.txt + finalize_response.json',
    p50_ms: realEval.summary.latency_ms.total.p50,
    p95_ms: realEval.summary.latency_ms.total.p95,
  },
  words,
  note: {
    S: finalize.soap.subjective,
    O: finalize.soap.objective,
    A: finalize.soap.assessment,
    P: finalize.soap.plan,
    icd: (finalize.billing_codes || []).map((c) => ({
      code: c.code,
      description: c.description,
    })),
  },
  fhir_excerpt: fhirExcerpt,
};

fs.mkdirSync(path.dirname(outJsonPath), { recursive: true });
fs.writeFileSync(outJsonPath, JSON.stringify(ribbonData, null, 2) + '\n');

// Build deterministic 2D SVG poster (uProgress = 0 speech ribbon -> 4 SOAP lane projections)
// Uses exact paper (#F4F3EF), ink (#131614), ink-70 (#3B403D), ink-55 (#5C625E), rule (#D5D2C8) palette
const W = 1200;
const H = 480;
const padX = 56;
const innerW = W - padX * 2;
const duration = ribbonData.meta.duration_seconds;

const centerlineY = 230;
const rulerTicks = [0, 15, 30, 45, 60, 75, 90]
  .map((sec) => {
    const x = (padX + (sec / duration) * innerW).toFixed(1);
    const mm = String(Math.floor(sec / 60)).padStart(2, '0');
    const ss = String(sec % 60).padStart(2, '0');
    return `<line x1="${x}" y1="36" x2="${x}" y2="418" stroke="#D5D2C8" stroke-width="1" stroke-dasharray="2 4" />
<text x="${x}" y="446" text-anchor="middle" fill="#5C625E" font-family="ui-monospace, monospace" font-size="11">${mm}:${ss}</text>`;
  })
  .join('\n');

// Compute spine curve points directly from real word timestamps & durations
const points = words.map((item, idx) => {
  const t = ((item.start + item.end) * 0.5) / duration;
  const wordDur = item.end - item.start;
  const x = padX + t * innerW;
  const speakerDir = item.speaker === 'Doctor' ? -1 : 1;
  const amp = Math.min(130, 28 + wordDur * 145);
  const y = centerlineY + speakerDir * amp * Math.sin(idx * 0.55 + t * Math.PI * 5);
  const halfHeight = Math.min(18, Math.max(4, wordDur * 28));
  return { x, y, halfHeight, speaker: item.speaker };
});

const upperEdge = points.map((p) => `${p.x.toFixed(1)},${(p.y - p.halfHeight).toFixed(1)}`).join(' L ');
const lowerEdge = [...points]
  .reverse()
  .map((p) => `${p.x.toFixed(1)},${(p.y + p.halfHeight).toFixed(1)}`)
  .join(' L ');
const ribbonPolygonPath = `M ${upperEdge} L ${lowerEdge} Z`;

// Merge per-word cadence strokes into 2 crisp paths (Doctor vs Patient) for compact ~8 KB SVG
const doctorCmds = [];
const patientCmds = [];
words.forEach((item, idx) => {
  const p = points[idx];
  const x1 = (padX + (item.start / duration) * innerW).toFixed(1);
  const x2 = Math.max(Number(x1) + 1.5, padX + (item.end / duration) * innerW).toFixed(1);
  const cmd = `M${x1} ${p.y.toFixed(1)}H${x2}`;
  if (item.speaker === 'Doctor') doctorCmds.push(cmd);
  else patientCmds.push(cmd);
});
const cadenceSegments = `<path d="${doctorCmds.join('')}" stroke="#131614" stroke-width="2" fill="none" />
  <path d="${patientCmds.join('')}" stroke="#3B403D" stroke-width="2" fill="none" />`;

// Projected structured SOAP lane rails on the right edge (S, O, A, P)
const lanes = [
  { key: 'S', y: 112 },
  { key: 'O', y: 190 },
  { key: 'A', y: 268 },
  { key: 'P', y: 346 },
]
  .map(
    (lane) => `<line x1="${padX}" y1="${lane.y}" x2="${W - padX}" y2="${lane.y}" stroke="#D5D2C8" stroke-width="1" />
<text x="20" y="${lane.y + 4}" fill="#131614" font-family="ui-monospace, monospace" font-size="12" font-weight="500">${lane.key}</text>`
  )
  .join('\n');

const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="A 90-second consultation drawn as one ribbon of ${words.length} words resolving into four note sections">
  <rect width="${W}" height="${H}" fill="#F4F3EF" />
  ${lanes}
  ${rulerTicks}
  <line x1="${padX}" y1="36" x2="${W - padX}" y2="36" stroke="#131614" stroke-width="1" />
  <line x1="${padX}" y1="418" x2="${W - padX}" y2="418" stroke="#131614" stroke-width="1" />
  <text x="${padX}" y="24" fill="#5C625E" font-family="ui-monospace, monospace" font-size="11">UPROGRESS 0.00 · ${words.length} WORDS · DOCTOR (-Y) / PATIENT (+Y)</text>
  <text x="${W - padX}" y="24" text-anchor="end" fill="#5C625E" font-family="ui-monospace, monospace" font-size="11">SOURCE: TRANSCRIPT_SORE_THROAT.TXT (${duration}S)</text>
  <path d="${ribbonPolygonPath}" fill="#131614" fill-opacity="0.08" stroke="#131614" stroke-width="1.25" />
  ${cadenceSegments}
</svg>\n`;

fs.writeFileSync(outSvgPath, svg);
console.log(
  `Generated ${outJsonPath} (${fs.statSync(outJsonPath).size} B, ${words.length} words) & ${outSvgPath} (${fs.statSync(outSvgPath).size} B)`
);
