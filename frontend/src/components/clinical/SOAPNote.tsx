'use client';

import React from 'react';
import CopyButton from '@/components/ui/CopyButton';
import StatusChip from '@/components/ui/StatusChip';
import type { SOAPNote as SOAPNoteType } from '@/types';

interface SOAPNoteProps {
  soap: SOAPNoteType | null;
  confidenceScore?: number;
  isLoading?: boolean;
}

const SECTIONS = [
  { key: 'subjective' as const, code: 'S', full: 'Subjective' },
  { key: 'objective' as const, code: 'O', full: 'Objective' },
  { key: 'assessment' as const, code: 'A', full: 'Assessment' },
  { key: 'plan' as const, code: 'P', full: 'Plan' },
];

export default function SOAPNote({ soap, confidenceScore, isLoading = false }: SOAPNoteProps) {
  const normalizedScore =
    confidenceScore != null
      ? confidenceScore > 1
        ? Math.round(confidenceScore)
        : Math.round(confidenceScore * 100)
      : null;

  return (
    <div className="border border-ink bg-surface">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-ink px-4 py-3">
        <div className="space-y-1">
          <h2 id="heading-soap-note" className="text-h2 text-ink">
            SOAP note
          </h2>
          <p className="font-mono text-micro text-ink-55">
            Four clinical sections generated from transcript
          </p>
        </div>

        {normalizedScore !== null ? (
          <StatusChip
            variant={normalizedScore >= 80 ? 'ok' : 'review'}
            label={
              normalizedScore >= 80
                ? `Auditor score ${normalizedScore}%`
                : `Auditor score ${normalizedScore}% · Requires review`
            }
          />
        ) : null}
      </div>

      {isLoading ? (
        <div className="p-6" role="status" aria-live="polite">
          <p className="font-mono text-meta text-ink-55">
            Generating Subjective, Objective, Assessment, and Plan sections…
          </p>
        </div>
      ) : !soap ? (
        <div className="p-6">
          <p className="font-sans text-body text-ink-70">
            No SOAP note generated yet. Finalize a recorded transcript to populate all four sections.
          </p>
        </div>
      ) : (
        <div className="divide-y divide-rule">
          {SECTIONS.map((sec) => {
            const content = soap[sec.key] || '';
            const headingId = `soap-section-${sec.key}`;
            return (
              <section key={sec.key} aria-labelledby={headingId} className="p-4 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-3">
                    <span className="inline-flex min-w-[24px] items-center justify-center border border-ink bg-paper px-2 py-1 font-mono text-micro font-medium text-ink">
                      {sec.code}
                    </span>
                    <h3 id={headingId} className="text-h3 text-ink">
                      {sec.full}
                    </h3>
                  </div>

                  {content ? (
                    <CopyButton value={content} ariaLabel={`Copy ${sec.full}`} />
                  ) : null}
                </div>

                <p className="font-sans text-body text-ink-70 whitespace-pre-wrap leading-relaxed">
                  {content || 'No clinical details recorded for this section.'}
                </p>
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
