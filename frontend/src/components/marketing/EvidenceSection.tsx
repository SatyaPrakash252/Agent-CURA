import React from 'react';
import CopyButton from '@/components/ui/CopyButton';
import Rule from '@/components/ui/Rule';

export interface EvidenceSectionProps {
  fhirJson: string;
}

export function EvidenceSection({ fhirJson }: EvidenceSectionProps) {
  return (
    <section
      id="evidence"
      aria-labelledby="heading-evidence"
      className="px-page pb-16 md:pb-24"
    >
      <div className="max-w-container mx-auto space-y-6">
        <Rule emphasis="strong" />

        <div className="space-y-3 max-w-prose">
          <h2 id="heading-evidence" className="text-h1 text-ink">
            Measured evidence from the repository
          </h2>
          <p className="font-serif text-body-lg text-ink-70">
            Every figure below comes directly from automated test runs, synthetic evaluation scripts and committed FHIR R4 fixtures.
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Artefacts 1 & 2 */}
          <div className="lg:col-span-5 space-y-6">
            <article className="border-t border-ink bg-surface p-6 border-b border-l border-r space-y-3">
              <div className="flex items-baseline justify-between gap-2">
                <h3 className="text-h3 text-ink">Test suites</h3>
                <span className="font-mono text-meta text-ink tabular-nums">
                  148 + 4 + 8
                </span>
              </div>
              <p className="font-sans text-body text-ink-70">
                148 backend unit tests across 15 offline suites, 4 PostgreSQL integration suites verified in GitHub Actions CI, and 8 Chromium accessibility and keyboard tests.
              </p>
              <a
                href="https://github.com/SatyaPrakash252/Agent-CURA/tree/master/backend/tests"
                target="_blank"
                rel="noreferrer"
                className="inline-flex min-h-[44px] items-center font-mono text-meta text-ink underline underline-offset-4 hover:text-ink-70"
              >
                Inspect backend/tests
              </a>
            </article>

            <article className="border border-ink bg-surface p-6 space-y-3">
              <div className="flex items-baseline justify-between gap-2">
                <h3 className="text-h3 text-ink">Evaluation harness</h3>
                <span className="font-mono text-meta text-ink tabular-nums">
                  code_f1 0.8333
                </span>
              </div>
              <p className="font-sans text-body text-ink-70">
                Live Groq 5-case synthetic run measured micro code F1 at{' '}
                <code className="font-mono text-meta text-ink">0.8333</code>, exact match rate{' '}
                <code className="font-mono text-meta text-ink">0.60</code>, zero forbidden-claim hallucinations, and 3,532.8 mean tokens per case. Offline CI fixture baseline checks 26 cases (<code className="font-mono text-meta text-ink">code_f1 0.9565</code>, 4/4 drug interactions).
              </p>
              <a
                href="https://github.com/SatyaPrakash252/Agent-CURA/tree/master/backend/evals"
                target="_blank"
                rel="noreferrer"
                className="inline-flex min-h-[44px] items-center font-mono text-meta text-ink underline underline-offset-4 hover:text-ink-70"
              >
                Inspect backend/evals
              </a>
            </article>
          </div>

          {/* Artefact 3: Real scrollable FHIR bundle excerpt */}
          <article className="lg:col-span-7 border border-ink bg-surface">
            <div className="px-4 py-3 border-b border-ink flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-h3 text-ink">HL7 FHIR R4 Bundle Excerpt</h3>
                <p className="font-mono text-micro text-ink-55">
                  SYNTHETIC-PHASE0-01 · Encounter + Condition J02.9
                </p>
              </div>
              <CopyButton value={fhirJson} label="Copy FHIR JSON" />
            </div>

            <pre
              tabIndex={0}
              aria-label="HL7 FHIR R4 bundle JSON excerpt"
              className="p-4 font-mono text-meta text-ink-70 overflow-auto max-h-[384px] bg-paper"
            >
              <code>{fhirJson}</code>
            </pre>
          </article>
        </div>
      </div>
    </section>
  );
}
