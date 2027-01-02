'use client';

import React from 'react';
import CopyButton from '@/components/ui/CopyButton';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import type { BillingCode } from '@/types';

interface BillingCodesProps {
  codes: BillingCode[];
}

export default function BillingCodes({ codes }: BillingCodesProps) {
  return (
    <section aria-labelledby="heading-billing-codes" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="heading-billing-codes" className="text-h2 text-ink">
          ICD-10 and billing codes
        </h2>
        <span className="font-mono text-meta text-ink-70 tabular-nums">
          {codes.length} code{codes.length === 1 ? '' : 's'}
        </span>
      </div>

      <Table regionLabel="ICD-10 and HCPCS billing codes">
        <TableCaption srOnly>
          Extracted clinical billing codes validated against ICD-10 lookup
        </TableCaption>
        <TableHead>
          <TableRow>
            <TableHeaderCell>Code</TableHeaderCell>
            <TableHeaderCell>Description</TableHeaderCell>
            <TableHeaderCell>System</TableHeaderCell>
            <TableHeaderCell className="text-right">Copy</TableHeaderCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {codes.length === 0 ? (
            <TableRow>
              <TableCell colSpan={4} className="py-6 text-center font-sans text-body text-ink-70">
                No billable codes extracted yet.
              </TableCell>
            </TableRow>
          ) : (
            codes.map((item, i) => (
              <TableRow key={`${item.code}-${i}`}>
                <TableCell mono className="font-medium whitespace-nowrap">
                  {item.code}
                </TableCell>
                <TableCell className="text-ink-70">{item.description || '—'}</TableCell>
                <TableCell mono className="whitespace-nowrap">
                  {item.code_type || 'ICD-10-CM'}
                </TableCell>
                <TableCell className="text-right">
                  <CopyButton
                    value={item.code}
                    label="Copy"
                    ariaLabel={`Copy code ${item.code}`}
                  />
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </section>
  );
}
