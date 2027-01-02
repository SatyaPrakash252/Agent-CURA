import React from 'react';
import StatusChip from '@/components/ui/StatusChip';
import Table, {
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';

const MAX_STAGE_LATENCY_MS = 1360;

const PIPELINE_ROWS = [
  {
    agent: 'Diarizer Refiner',
    model: 'openai/gpt-oss-20b',
    role: 'Relabels speaker turns when Whisper fallback runs; bypassed when Deepgram is active',
    latencyMs: 'Bypassed',
    numericMs: 0,
  },
  {
    agent: 'Scribe',
    model: 'openai/gpt-oss-120b',
    role: 'Drafts Subjective, Objective, Assessment and Plan text; returns null note on vendor failure',
    latencyMs: '688',
    numericMs: 688,
  },
  {
    agent: 'Auditor',
    model: 'openai/gpt-oss-20b',
    role: 'Verifies statements against transcript text and surfaces unsupported or contradictory items',
    latencyMs: '953',
    numericMs: 953,
  },
  {
    agent: 'Billing',
    model: 'openai/gpt-oss-20b',
    role: 'Extracts clinical intents and checks codes against 100 local ICD-10-CM entries',
    latencyMs: '1,360',
    numericMs: 1360,
  },
];

export function PipelineSection() {
  return (
    <section
      id="pipeline"
      aria-labelledby="heading-pipeline"
      className="px-page py-16 md:py-24"
    >
      <div className="max-w-container mx-auto space-y-6">
        <div className="space-y-3 max-w-prose">
          <h2 id="heading-pipeline" className="text-h1 text-ink">
            Four pipeline stages, measured in milliseconds
          </h2>
          <p className="font-serif text-body-lg text-ink-70">
            Finalising runs a single Postgres-queued worker pass across Groq free-tier models, timed per stage across five synthetic gold consultations on 31 December 2026.
          </p>
        </div>

        <Table regionLabel="Clinical pipeline agents and latency">
          <TableCaption>
            Measured p50 stage durations across 5 live synthetic Groq runs (total median 2,704 ms, p95 4,562 ms)
          </TableCaption>
          <TableHead>
            <TableRow>
              <TableHeaderCell>Agent</TableHeaderCell>
              <TableHeaderCell>Model</TableHeaderCell>
              <TableHeaderCell>Job</TableHeaderCell>
              <TableHeaderCell numeric>p50 Latency (ms)</TableHeaderCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {PIPELINE_ROWS.map((row) => {
              const barPct =
                row.numericMs > 0
                  ? Math.round((row.numericMs / MAX_STAGE_LATENCY_MS) * 100)
                  : 0;
              return (
                <TableRow key={row.agent}>
                  <TableCell className="font-medium text-ink whitespace-nowrap">
                    {row.agent}
                  </TableCell>
                  <TableCell mono className="whitespace-nowrap">
                    {row.model}
                  </TableCell>
                  <TableCell className="text-ink-70 min-w-[220px]">{row.role}</TableCell>
                  <TableCell numeric>
                    <div className="inline-flex items-center justify-end gap-3 w-full">
                      {barPct > 0 ? (
                        <span
                          aria-hidden="true"
                          className="hidden sm:block w-24 h-[6px] border border-rule bg-paper overflow-hidden shrink-0"
                        >
                          <span
                            data-testid={`pipeline-bar-${row.agent.toLowerCase()}`}
                            className="cura-pipeline-bar-fill block h-full bg-ink"
                            style={{ width: `${barPct}%` }}
                          />
                        </span>
                      ) : null}
                      <span className="min-w-[56px] text-right font-mono tabular-nums">
                        {row.latencyMs}
                      </span>
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>

        <div className="flex flex-wrap items-start gap-3 pt-2">
          <StatusChip variant="review" label="Requires review" />
          <p className="font-serif text-body text-ink-70 max-w-prose">
            When the Auditor flags a discrepancy or deterministic rules catch a drug interaction or dosage issue, the record carries a Requires review flag and raw upstream errors are never saved as clinical prose.
          </p>
        </div>
      </div>
    </section>
  );
}
