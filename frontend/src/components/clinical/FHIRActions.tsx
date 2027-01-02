'use client';

import React, { useState } from 'react';
import Button from '@/components/ui/Button';
import CopyButton from '@/components/ui/CopyButton';
import StatusChip from '@/components/ui/StatusChip';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import { authFetch } from '@/lib/authClient';
import { API_V1 } from '@/lib/constants';
import type { ClinicalIntent } from '@/types';

interface FHIRActionsProps {
  sessionId?: string;
  intents: ClinicalIntent[];
  fhirBundle?: Record<string, unknown> | null;
}

const TYPE_LABELS: Record<string, string> = {
  LAB: 'Lab / Imaging',
  MEDICINE: 'Prescription',
  FOLLOWUP: 'Follow-up',
  REFERRAL: 'Referral',
};

export default function FHIRActions({
  sessionId,
  intents,
  fhirBundle,
}: FHIRActionsProps) {
  const [expandedJson, setExpandedJson] = useState(true);
  const [transmitted, setTransmitted] = useState<Set<number>>(new Set());
  const [transmitError, setTransmitError] = useState('');

  const handleTransmit = async (index: number) => {
    setTransmitError('');
    if (!sessionId) {
      setTransmitError('Cannot transmit before consultation session ID is assigned.');
      return;
    }

    try {
      const res = await authFetch(`${API_V1}/fhir/transmit/${encodeURIComponent(sessionId)}`, {
        method: 'POST',
      });
      if (res.ok) {
        setTransmitted((prev) => new Set(prev).add(index));
      } else {
        setTransmitError(`FHIR transmission failed (${res.status}).`);
      }
    } catch {
      setTransmitError('Network error while transmitting FHIR bundle.');
    }
  };

  const fhirText = fhirBundle ? JSON.stringify(fhirBundle, null, 2) : '';

  return (
    <section aria-labelledby="heading-fhir-bundle" className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="heading-fhir-bundle" className="text-h2 text-ink">
          Clinical intents and FHIR R4 bundle
        </h2>
        <span className="font-mono text-meta text-ink-70 tabular-nums">
          {intents.length} intent{intents.length === 1 ? '' : 's'}
        </span>
      </div>

      {transmitError ? (
        <p role="alert" className="border border-accent bg-surface px-4 py-2 font-sans text-meta text-accent">
          {transmitError}
        </p>
      ) : null}

      <Table regionLabel="Clinical intents and EHR transmission actions">
        <TableCaption srOnly>Follow-up orders extracted from finalized plan</TableCaption>
        <TableHead>
          <TableRow>
            <TableHeaderCell>Type</TableHeaderCell>
            <TableHeaderCell>Order / Intent</TableHeaderCell>
            <TableHeaderCell>Urgency</TableHeaderCell>
            <TableHeaderCell className="text-right">Action</TableHeaderCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {intents.length === 0 ? (
            <TableRow>
              <TableCell colSpan={4} className="py-6 text-center font-sans text-body text-ink-70">
                No follow-up orders or referrals extracted yet.
              </TableCell>
            </TableRow>
          ) : (
            intents.map((intent, i) => {
              const done = transmitted.has(i);
              const urgent = intent.urgency?.toLowerCase() === 'urgent';
              return (
                <TableRow key={`${intent.type}-${i}`}>
                  <TableCell mono className="whitespace-nowrap">
                    {TYPE_LABELS[intent.type] || intent.type}
                  </TableCell>
                  <TableCell>{intent.item}</TableCell>
                  <TableCell>
                    <StatusChip
                      variant={urgent ? 'review' : 'neutral'}
                      label={urgent ? `${intent.urgency} · Requires review` : intent.urgency || 'routine'}
                    />
                  </TableCell>
                  <TableCell className="text-right">
                    {done ? (
                      <StatusChip variant="ok" label="Transmitted" />
                    ) : (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void handleTransmit(i)}
                      >
                        Transmit
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              );
            })
          )}
        </TableBody>
      </Table>

      <div className="border border-ink bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule px-4 py-3">
          <button
            type="button"
            aria-expanded={expandedJson}
            onClick={() => setExpandedJson((prev) => !prev)}
            className="min-h-[36px] font-mono text-meta font-medium text-ink underline-offset-4 hover:underline"
          >
            {expandedJson ? 'Hide FHIR R4 JSON' : 'Show FHIR R4 JSON'}
          </button>

          {fhirBundle ? (
            <CopyButton value={fhirText} label="Copy FHIR JSON" />
          ) : null}
        </div>

        {expandedJson ? (
          fhirBundle ? (
            <pre
              tabIndex={0}
              aria-label="FHIR R4 bundle JSON"
              className="p-4 bg-paper font-mono text-micro text-ink overflow-auto max-h-[320px]"
            >
              <code>{fhirText}</code>
            </pre>
          ) : (
            <p className="p-4 font-sans text-body text-ink-70">
              No FHIR bundle serialized yet.
            </p>
          )
        ) : null}
      </div>
    </section>
  );
}
