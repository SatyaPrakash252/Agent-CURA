'use client';

import React from 'react';
import StatusChip from '@/components/ui/StatusChip';
import { CheckIcon, WarningIcon } from '@/components/icons';
import type { SafetyFlag } from '@/types';

interface SafetyAlertsProps {
  flags: SafetyFlag[];
  hasResult?: boolean;
}

export default function SafetyAlerts({ flags, hasResult = true }: SafetyAlertsProps) {
  if (!hasResult) {
    return null;
  }

  if (flags.length === 0) {
    return (
      <section
        aria-labelledby="heading-safety-audit"
        className="border border-ink bg-surface px-4 py-3 flex items-start gap-3"
      >
        <CheckIcon size={18} className="shrink-0 text-ink mt-px" />
        <div className="space-y-1">
          <h2 id="heading-safety-audit" className="font-mono text-meta font-medium text-ink">
            Clinical audit passed
          </h2>
          <p className="font-sans text-meta text-ink-70">
            No contraindications, dosage range conflicts, or medication discrepancies flagged by rules or auditor pass.
          </p>
        </div>
      </section>
    );
  }

  const requiresReviewCount = flags.filter((f) => f.requires_review || f.level === 'CRITICAL').length;

  return (
    <section
      aria-labelledby="heading-safety-audit"
      className="border border-accent bg-surface"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-accent px-4 py-3">
        <div className="flex items-center gap-2 text-accent">
          <WarningIcon size={18} />
          <h2 id="heading-safety-audit" className="text-h3 text-accent">
            Safety alerts — Requires review
          </h2>
        </div>

        <StatusChip
          variant="review"
          requiresReview
          label={`${requiresReviewCount || flags.length} flagged · Requires review`}
        />
      </div>

      <ul className="divide-y divide-rule">
        {flags.map((flag, i) => (
          <li
            key={i}
            className="border-l-2 border-l-accent px-4 py-3 space-y-2"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-micro font-medium text-accent">
                [{flag.level}]
              </span>
              {flag.requires_review ? (
                <span className="font-mono text-micro text-accent">Requires review</span>
              ) : null}
            </div>
            <p className="font-sans text-body text-ink">{flag.message}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
