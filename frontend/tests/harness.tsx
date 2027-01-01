'use client';

import React, { useState } from 'react';
import { createRoot } from 'react-dom/client';
import Button from '../src/components/ui/Button';
import CopyButton from '../src/components/ui/CopyButton';
import Dialog from '../src/components/ui/Dialog';
import Field from '../src/components/ui/Field';
import Meter from '../src/components/ui/Meter';
import Rule from '../src/components/ui/Rule';
import StatusChip from '../src/components/ui/StatusChip';
import Table, {
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '../src/components/ui/Table';
import TextField from '../src/components/ui/TextField';
import { ToastContainer } from '../src/components/ui/Toast';
import Wordmark from '../src/components/ui/Wordmark';
import {
  ArrowIcon,
  CheckIcon,
  CloseIcon,
  MicIcon,
  SwapIcon,
  WarningIcon,
} from '../src/components/icons';

function PrimitivesHarness() {
  const [buttonClicks, setButtonClicks] = useState(0);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [patientId, setPatientId] = useState('PAT-1001');
  const [notes, setNotes] = useState('');
  const [fieldError, setFieldError] = useState('');
  const [meterActive, setMeterActive] = useState(true);
  const [toasts, setToasts] = useState<
    Array<{ id: string; type: 'success' | 'error' | 'warning' | 'info'; message: string }>
  >([
    {
      id: 't1',
      type: 'warning',
      message: 'Synthetic dosage interaction flagged.',
    },
    {
      id: 't2',
      type: 'success',
      message: 'Transcript exported.',
    },
  ]);

  const dismissToast = (id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  };

  return (
    <div className="min-h-screen bg-paper text-ink p-6">
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />

      <main id="main-content" className="max-w-container mx-auto space-y-8">
        <header className="flex items-center justify-between border-b border-ink pb-4">
          <div className="flex items-baseline gap-4">
            <Wordmark className="text-h2" />
            <span className="font-mono text-meta text-ink-55">
              Phase 2 UI Primitives Showcase
            </span>
          </div>
          <span className="font-mono text-meta text-ink-70 tabular-nums" data-testid="click-count">
            Actions: {buttonClicks}
          </span>
        </header>

        <section aria-labelledby="heading-primitives" className="space-y-6">
          <h1 id="heading-primitives" className="text-h1 text-ink">
            Design System Primitives
          </h1>

          <Rule emphasis="subtle" />

          {/* Buttons & CopyButton */}
          <div className="space-y-3">
            <h2 className="text-h3 text-ink">Buttons &amp; Clipboard Copy</h2>
            <div className="flex flex-wrap items-center gap-3">
              <Button
                variant="primary"
                size="md"
                data-testid="btn-primary"
                onClick={() => setButtonClicks((c) => c + 1)}
              >
                <MicIcon size={20} />
                <span>Start recording</span>
              </Button>
              <Button
                variant="secondary"
                size="md"
                data-testid="btn-secondary"
                onClick={() => setDialogOpen(true)}
              >
                <span>Open review dialog</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                data-testid="btn-ghost"
                onClick={() => setButtonClicks((c) => c + 1)}
              >
                <SwapIcon size={20} />
                <span>Swap speakers</span>
              </Button>
              <Button variant="danger" size="md" disabled data-testid="btn-disabled">
                Disabled delete
              </Button>
              <CopyButton value="J02.9" label="Copy J02.9" ariaLabel="Copy J02.9 to clipboard" />
            </div>
          </div>

          <Rule emphasis="subtle" />

          {/* Status Chips & Hand-Drawn Icons */}
          <div className="space-y-3">
            <h2 className="text-h3 text-ink">Status Chips &amp; Six Hand-Drawn Icons</h2>
            <div className="flex flex-wrap items-center gap-3">
              <StatusChip variant="ok" label="Verified" />
              <StatusChip variant="review" label="Requires review" />
              <StatusChip variant="active" label="Transcribing" livePulse />
              <StatusChip variant="neutral" label="ICD-10-CM" />
            </div>
            <div className="flex flex-wrap items-center gap-4 border border-rule bg-surface p-3 text-ink">
              <MicIcon size={20} />
              <WarningIcon size={20} />
              <CheckIcon size={20} />
              <CloseIcon size={20} />
              <ArrowIcon size={20} direction="right" />
              <SwapIcon size={20} />
            </div>
          </div>

          <Rule emphasis="subtle" />

          {/* Meter (12 bars) */}
          <div className="space-y-3">
            <h2 className="text-h3 text-ink">Audio Level Meter (12 DOM Bars)</h2>
            <div className="flex flex-wrap items-center gap-4">
              <Meter
                active={meterActive}
                levels={[0.2, 0.45, 0.7, 0.9, 0.65, 0.4, 0.55, 0.85, 0.5, 0.3, 0.6, 0.25]}
                label="Active consultation audio meter"
              />
              <Meter active={false} levels={[]} label="Idle consultation audio meter" />
              <Meter
                active
                reducedMotion
                levels={[0.9, 0.9, 0.9]}
                label="Reduced motion audio meter"
              />
              <Button
                variant="secondary"
                size="sm"
                data-testid="toggle-meter"
                onClick={() => setMeterActive((v) => !v)}
              >
                Toggle live meter
              </Button>
            </div>
          </div>

          <Rule emphasis="subtle" />

          {/* Fields & TextField */}
          <div className="grid grid-cols-1 gap-6 max-w-prose">
            <h2 className="text-h3 text-ink">Accessible Form Fields</h2>
            <Field
              label="Synthetic Patient ID"
              required
              hint="Format: PAT-XXXX (no real patient names)"
              error={fieldError || undefined}
            >
              <TextField
                mono
                value={patientId}
                onChange={(e) => {
                  const v = e.target.value;
                  setPatientId(v);
                  setFieldError(v.trim().length === 0 ? 'Patient ID requires review' : '');
                }}
              />
            </Field>
            <Field label="Clinical Intake Summary">
              <TextField
                multiline
                rows={3}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Sore throat for 3 days, afebrile."
              />
            </Field>
          </div>

          <Rule emphasis="subtle" />

          {/* Table */}
          <div className="space-y-3">
            <h2 className="text-h3 text-ink">Tabular Instrument Data</h2>
            <Table>
              <TableCaption>Billing Code Candidates (Local 100-Code Subset)</TableCaption>
              <TableHead>
                <TableRow>
                  <TableHeaderCell>Code</TableHeaderCell>
                  <TableHeaderCell>Description</TableHeaderCell>
                  <TableHeaderCell>System</TableHeaderCell>
                  <TableHeaderCell numeric>Duration (ms)</TableHeaderCell>
                </TableRow>
              </TableHead>
              <TableBody>
                <TableRow interactive>
                  <TableCell mono>J02.9</TableCell>
                  <TableCell>Acute pharyngitis, unspecified</TableCell>
                  <TableCell mono>ICD-10-CM</TableCell>
                  <TableCell numeric>1,360</TableCell>
                </TableRow>
                <TableRow interactive>
                  <TableCell mono>R50.9</TableCell>
                  <TableCell>Fever, unspecified</TableCell>
                  <TableCell mono>ICD-10-CM</TableCell>
                  <TableCell numeric>953</TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </div>
        </section>

        <Dialog
          open={dialogOpen}
          onClose={() => setDialogOpen(false)}
          title="Confirm synthetic sign-off"
          description="Verify that a clinician reviewed all safety alerts before transmission."
          footer={
            <>
              <Button variant="ghost" onClick={() => setDialogOpen(false)}>
                Cancel
              </Button>
              <Button variant="primary" onClick={() => setDialogOpen(false)}>
                Confirm review
              </Button>
            </>
          }
        >
          <p className="font-serif text-body-lg text-ink max-w-prose">
            This dialog locks focus within the panel until closed by Escape, the Close button, or
            an action button, then returns focus to its trigger.
          </p>
        </Dialog>
      </main>
    </div>
  );
}

const rootEl = document.getElementById('root');
if (rootEl) {
  createRoot(rootEl).render(<PrimitivesHarness />);
}
