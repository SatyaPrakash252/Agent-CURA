'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import AudioRecorder, { type RecorderTelemetry } from '@/components/consultation/AudioRecorder';
import LiveTranscript from '@/components/consultation/LiveTranscript';
import SpeakerLabels from '@/components/consultation/SpeakerLabels';
import BillingCodes from '@/components/clinical/BillingCodes';
import FHIRActions from '@/components/clinical/FHIRActions';
import SafetyAlerts from '@/components/clinical/SafetyAlerts';
import SOAPNote from '@/components/clinical/SOAPNote';
import Button from '@/components/ui/Button';
import Field from '@/components/ui/Field';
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
import TextField from '@/components/ui/TextField';
import { ToastContainer } from '@/components/ui/Toast';
import { SwapIcon, WarningIcon } from '@/components/icons';
import { useToast } from '@/hooks/useToast';
import { authFetch } from '@/lib/authClient';
import { API_BASE_URL, API_V1 } from '@/lib/constants';
import { generateReport } from '@/lib/generateReport';
import type {
  ConsultationResult,
  FailureReason,
  PatientResponse,
  SpeakerSegment,
  TranscriptChunk,
} from '@/types';

type WorkspacePhase =
  | 'idle'
  | 'cold_start'
  | 'recording'
  | 'transcribing'
  | 'finalising'
  | 'done'
  | 'failed';

interface PipelineStepRow {
  step: string;
  detail: string;
  status: 'pending' | 'running' | 'done' | 'failed';
  durationLabel: string;
}

const FAILURE_REASON_MESSAGES: Record<FailureReason, string> = {
  llm_unavailable:
    'The clinical model endpoint is unavailable or circuit-broken. Your captured transcript is preserved below for retry.',
  llm_timeout:
    'The pipeline exceeded its per-request timeout. Your captured transcript is preserved below for retry.',
  invalid_model_output:
    'Model output failed structured schema validation cleanly without corrupting clinical records.',
  transcription_empty:
    'No spoken transcript text was available to summarize.',
};

function genIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `cura-idem-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function genPatientId(): string {
  return `PAT-${Math.floor(1000 + Math.random() * 9000)}`;
}

function countWords(segs: SpeakerSegment[]): number {
  return segs
    .map((s) => s.text.trim())
    .filter(Boolean)
    .join(' ')
    .split(/\s+/)
    .filter(Boolean).length;
}

export default function ConsultationPage() {
  const [patientId, setPatientId] = useState(() => genPatientId());
  const [sessionId, setSessionId] = useState('');
  const [isRecording, setIsRecording] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [segments, setSegments] = useState<SpeakerSegment[]>([]);
  const [result, setResult] = useState<ConsultationResult | null>(null);
  const [pdfLoading, setPdfLoading] = useState(false);

  // Explicit state machine + cold-start banner telemetry
  const [apiColdState, setApiColdState] = useState<'ready' | 'waking' | 'offline'>('ready');
  const [coldAttempt, setColdAttempt] = useState(1);
  const [recorderTelemetry, setRecorderTelemetry] = useState<RecorderTelemetry>({
    wsStatus: 'disconnected',
    sttEngine: 'deepgram',
    elapsedSeconds: 0,
    permissionState: 'prompt',
    uploadState: 'idle',
  });
  const [stepRows, setStepRows] = useState<PipelineStepRow[]>([]);
  const [totalTimingSummary, setTotalTimingSummary] = useState('');
  const [liveAnnouncement, setLiveAnnouncement] = useState(
    'Standby. Register or choose a patient and start recording.'
  );

  // Patient intake (carries entered values forward across the session; WCAG 3.3.7)
  const [patientMode, setPatientMode] = useState<'select' | 'new'>('new');
  const [existingPatients, setExistingPatients] = useState<PatientResponse[]>([]);
  const [patientName, setPatientName] = useState('');
  const [patientAge, setPatientAge] = useState('');
  const [patientGender, setPatientGender] = useState('Unknown');
  const [patientContact, setPatientContact] = useState('');
  const [patientNotes, setPatientNotes] = useState('');
  const [activeLanguage, setActiveLanguage] = useState('auto');
  const [activeSpeaker, setActiveSpeaker] = useState<'auto' | 'Doctor' | 'Patient'>('auto');

  const idempotencyKeyRef = useRef('');
  const isMountedRef = useRef(true);
  const { toasts, dismissToast, success: toastSuccess, error: toastError } = useToast();

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const probeApi = useCallback(async (maxRetries = 3) => {
    let delay = 3000;
    for (let i = 0; i < maxRetries; i++) {
      if (!isMountedRef.current) return;
      if (i > 0) {
        setColdAttempt(i + 1);
        setApiColdState('waking');
        setLiveAnnouncement(`Waking the API · usually 40s · attempt ${i + 1}`);
      }
      const slowHint = setTimeout(() => {
        if (isMountedRef.current && apiColdState !== 'ready') {
          setApiColdState('waking');
        }
      }, 1200);
      try {
        const res = await fetch(`${API_V1}/health`, {
          signal: AbortSignal.timeout(10000),
          cache: 'no-store',
        });
        clearTimeout(slowHint);
        if (res.ok && isMountedRef.current) {
          setApiColdState('ready');
          return;
        }
      } catch {
        clearTimeout(slowHint);
      }
      if (i < maxRetries - 1) {
        setColdAttempt(i + 1);
        setApiColdState('waking');
        await new Promise((r) => setTimeout(r, delay));
        delay *= 2;
      }
    }
    if (isMountedRef.current) setApiColdState('offline');
    // Intentionally excludes apiColdState to probe only on mount / explicit retry
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fetchExistingPatients = useCallback(async () => {
    try {
      const res = await authFetch(`${API_V1}/patients/?limit=100`);
      if (res.ok && isMountedRef.current) {
        setExistingPatients((await res.json()) as PatientResponse[]);
      }
    } catch {
      // Non-fatal in case API is still cold-starting
    }
  }, []);

  useEffect(() => {
    void probeApi();
    void fetchExistingPatients();
  }, [probeApi, fetchExistingPatients]);

  const genSessionId = () => `session-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

  const handleTranscriptChunk = useCallback(
    (chunk: TranscriptChunk) => {
      const resolvedSpeaker =
        activeSpeaker !== 'auto' ? activeSpeaker : chunk.speaker || 'Doctor';

      const newSeg: SpeakerSegment = {
        speaker: resolvedSpeaker,
        text: chunk.text,
        start_time: chunk.timestamp,
        end_time: chunk.timestamp + 1,
        is_final: chunk.is_final,
      };

      setSegments((prev) => {
        if (prev.length > 0 && !prev[prev.length - 1].is_final) {
          return [...prev.slice(0, -1), newSeg];
        }
        return [...prev, newSeg];
      });
    },
    [activeSpeaker]
  );

  const handleStart = () => {
    const sid = genSessionId();
    setSessionId(sid);
    setIsRecording(true);
    setResult(null);
    setStepRows([]);
    setTotalTimingSummary('');
    setLiveAnnouncement('Recording audio');

    if (result) {
      setSegments([]);
      if (patientMode === 'new') {
        setPatientId(genPatientId());
        setPatientName('');
        setPatientAge('');
        setPatientGender('Unknown');
        setPatientContact('');
        setPatientNotes('');
      }
    }
  };

  const handleStop = () => {
    setIsRecording(false);
    setSegments((prev) => {
      const wc = countWords(prev);
      setLiveAnnouncement(
        wc > 0 ? `Transcript ready, ${wc} words` : 'Recording stopped cleanly.'
      );
      return prev;
    });
  };

  const handleClear = () => {
    setIsRecording(false);
    setSegments([]);
    setResult(null);
    setSessionId('');
    setStepRows([]);
    setTotalTimingSummary('');
    idempotencyKeyRef.current = '';
    setLiveAnnouncement('Workspace cleared.');
    if (patientMode === 'new') {
      setPatientId(genPatientId());
      setPatientName('');
      setPatientAge('');
      setPatientGender('Unknown');
      setPatientContact('');
      setPatientNotes('');
    }
  };

  const handleEditTranscript = (index: number, newText: string) => {
    setSegments((prev) => prev.map((s, i) => (i === index ? { ...s, text: newText } : s)));
  };

  const handleToggleSpeaker = (index: number) => {
    setSegments((prev) =>
      prev.map((s, i) =>
        i === index ? { ...s, speaker: s.speaker === 'Doctor' ? 'Patient' : 'Doctor' } : s
      )
    );
  };

  const handleSwapAllSpeakers = () => {
    setSegments((prev) =>
      prev.map((s) => ({
        ...s,
        speaker: s.speaker === 'Doctor' ? 'Patient' : 'Doctor',
      }))
    );
    setLiveAnnouncement('Swapped Doctor and Patient labels across transcript turns.');
  };

  const handleFinalize = async (forceNewAttempt = false) => {
    if (segments.length === 0) {
      toastError('Capture transcript segments before finalizing.');
      return;
    }

    if (patientMode === 'new') {
      if (!patientName.trim()) {
        toastError("Enter the patient's Full name before finalizing.");
        return;
      }
      if (!patientId.trim()) {
        toastError('Enter a valid Patient ID.');
        return;
      }
      if (patientAge && (Number.isNaN(parseInt(patientAge, 10)) || parseInt(patientAge, 10) <= 0)) {
        toastError('Age must be greater than zero.');
        return;
      }
    } else if (!patientId) {
      toastError('Select a registered patient record before finalizing.');
      return;
    }

    setIsProcessing(true);
    setTotalTimingSummary('');
    const tTotalStart = performance.now();

    if (forceNewAttempt || !idempotencyKeyRef.current) {
      idempotencyKeyRef.current = genIdempotencyKey();
    }
    const finalSessionId = forceNewAttempt || !sessionId ? genSessionId() : sessionId;
    if (finalSessionId !== sessionId) setSessionId(finalSessionId);

    setStepRows([
      {
        step: '1. Enqueue consultation',
        detail: 'POST /api/v1/consultation/finalize (Idempotency-Key)',
        status: 'running',
        durationLabel: 'running…',
      },
      {
        step: '2. Worker queue',
        detail: 'Pending postgres job lease',
        status: 'pending',
        durationLabel: 'pending',
      },
      {
        step: '3. Clinical pipeline',
        detail: 'Scribe -> Auditor -> Billing -> FHIR bundle',
        status: 'pending',
        durationLabel: 'pending',
      },
    ]);
    setLiveAnnouncement('Submitting transcript to consultation queue');

    try {
      const transcript = segments.map((s) => `${s.speaker}: ${s.text}`).join('\n');
      const tEnqueueStart = performance.now();

      const res = await authFetch(`${API_V1}/consultation/finalize`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Idempotency-Key': idempotencyKeyRef.current,
        },
        body: JSON.stringify({
          session_id: finalSessionId,
          patient_id: patientId,
          transcript,
          speaker_segments: segments,
          patient_name: patientMode === 'new' ? patientName : undefined,
          patient_age:
            patientMode === 'new' && patientAge ? parseInt(patientAge, 10) : undefined,
          patient_gender: patientMode === 'new' ? patientGender : undefined,
          patient_contact: patientMode === 'new' ? patientContact : undefined,
          patient_notes: patientMode === 'new' ? patientNotes : undefined,
        }),
      });

      const enqueueMs = Math.round(performance.now() - tEnqueueStart);

      if (!res.ok) {
        const errPayload = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        const msg =
          res.status === 401
            ? 'Authentication expired; sign in again.'
            : res.status === 429
            ? errPayload.detail || 'Rate limit or daily quota reached.'
            : errPayload.detail || `Server error (${res.status}).`;

        setStepRows((prev) =>
          prev.map((row, idx) =>
            idx === 0 ? { ...row, status: 'failed', durationLabel: `${enqueueMs} ms` } : row
          )
        );
        setLiveAnnouncement(`Finalization rejected: ${msg}`);
        toastError(msg);
        return;
      }

      const payload = await res.json();

      // Direct result path
      if (!payload.status_url) {
        const totalSec = ((performance.now() - tTotalStart) / 1000).toFixed(2);
        const directRes = payload as ConsultationResult;
        idempotencyKeyRef.current = '';
        setResult(directRes);
        const ok = directRes.status !== 'failed';

        setStepRows([
          {
            step: '1. Enqueue consultation',
            detail: 'Returned complete payload synchronously',
            status: 'done',
            durationLabel: `${enqueueMs} ms`,
          },
          {
            step: '2. Worker queue',
            detail: 'Bypassed queue delay',
            status: 'done',
            durationLabel: '0.00s',
          },
          {
            step: '3. Clinical pipeline',
            detail: ok ? 'Scribe -> Auditor -> Billing -> FHIR bundle' : 'Pipeline halted safely',
            status: ok ? 'done' : 'failed',
            durationLabel: `${totalSec}s`,
          },
        ]);
        setTotalTimingSummary(
          `Finalised in ${totalSec}s · enqueue ${enqueueMs} ms · queue 0.00s · pipeline ${totalSec}s`
        );
        announceOutcome(directRes, totalSec);
        if (ok) void fetchExistingPatients();
        return;
      }

      // Async 202 polling path
      setStepRows([
        {
          step: '1. Enqueue consultation',
          detail: `Accepted job #${payload.job_id ?? 'queued'}`,
          status: 'done',
          durationLabel: `${enqueueMs} ms`,
        },
        {
          step: '2. Worker queue',
          detail: 'Waiting for background worker pickup',
          status: 'running',
          durationLabel: 'queued…',
        },
        {
          step: '3. Clinical pipeline',
          detail: 'Scribe -> Auditor -> Billing -> FHIR bundle',
          status: 'pending',
          durationLabel: 'pending',
        },
      ]);
      setLiveAnnouncement('Consultation queued. Waiting for clinical pipeline worker.');

      const statusUrl = payload.status_url.startsWith('http')
        ? payload.status_url
        : `${API_BASE_URL}${payload.status_url}`;

      const tQueueStart = performance.now();
      let tRunStart: number | null = null;
      let queueMs = 0;

      for (let i = 0; i < 60; i++) {
        if (!isMountedRef.current) return;
        await new Promise((r) => setTimeout(r, 1500));
        if (!isMountedRef.current) return;

        const pollRes = await authFetch(statusUrl);
        if (!pollRes.ok) continue;
        const pollData = (await pollRes.json()) as ConsultationResult;

        if (pollData.status === 'queued') {
          const waited = ((performance.now() - tQueueStart) / 1000).toFixed(2);
          setStepRows((prev) =>
            prev.map((row, idx) =>
              idx === 1 ? { ...row, status: 'running', durationLabel: `${waited}s` } : row
            )
          );
          continue;
        }

        if (pollData.status === 'running') {
          if (tRunStart === null) {
            tRunStart = performance.now();
            queueMs = tRunStart - tQueueStart;
            setLiveAnnouncement('Running Scribe, Auditor, and Billing agents');
          }
          const qSec = (queueMs / 1000).toFixed(2);
          const rSec = ((performance.now() - tRunStart) / 1000).toFixed(2);
          setStepRows([
            {
              step: '1. Enqueue consultation',
              detail: `Accepted job #${payload.job_id ?? ''}`,
              status: 'done',
              durationLabel: `${enqueueMs} ms`,
            },
            {
              step: '2. Worker queue',
              detail: 'Picked up by worker',
              status: 'done',
              durationLabel: `${qSec}s`,
            },
            {
              step: '3. Clinical pipeline',
              detail: 'Executing Scribe -> Auditor -> Billing',
              status: 'running',
              durationLabel: `${rSec}s`,
            },
          ]);
          continue;
        }

        const tEnd = performance.now();
        if (tRunStart === null) {
          queueMs = 0;
          tRunStart = tQueueStart;
        }
        const qSec = (queueMs / 1000).toFixed(2);
        const rSec = ((tEnd - tRunStart) / 1000).toFixed(2);
        const totalSec = ((tEnd - tTotalStart) / 1000).toFixed(2);
        const ok = pollData.status !== 'failed';

        idempotencyKeyRef.current = '';
        setResult(pollData);
        setStepRows([
          {
            step: '1. Enqueue consultation',
            detail: `Accepted job #${payload.job_id ?? ''}`,
            status: 'done',
            durationLabel: `${enqueueMs} ms`,
          },
          {
            step: '2. Worker queue',
            detail: 'Dequeued cleanly',
            status: 'done',
            durationLabel: `${qSec}s`,
          },
          {
            step: '3. Clinical pipeline',
            detail: ok ? 'SOAP, ICD-10, audit, FHIR bundle ready' : 'Halted safely without partial clinical output',
            status: ok ? 'done' : 'failed',
            durationLabel: `${rSec}s`,
          },
        ]);
        setTotalTimingSummary(
          `Finalised in ${totalSec}s · enqueue ${enqueueMs} ms · queue ${qSec}s · pipeline ${rSec}s`
        );
        announceOutcome(pollData, totalSec);
        if (ok) void fetchExistingPatients();
        return;
      }

      setLiveAnnouncement('Processing timed out while polling. Check History shortly.');
      toastError('Pipeline timed out while polling. Retry finalize safely or inspect History.');
    } catch {
      setLiveAnnouncement('Network error submitting consultation. Transcript preserved.');
      toastError('Network error. Click Finalize again to retry cleanly with the same key.');
    } finally {
      setIsProcessing(false);
    }
  };

  const announceOutcome = (outcome: ConsultationResult, totalSec: string) => {
    if (outcome.status === 'failed') {
      const msg =
        (outcome.failure_reason && FAILURE_REASON_MESSAGES[outcome.failure_reason]) ||
        'Consultation processing failed.';
      setLiveAnnouncement(`Consultation finalization failed: ${msg}`);
      toastError(msg);
      return;
    }

    const codeCount = outcome.billing_codes?.length ?? 0;
    const flagCount = outcome.safety_flags?.filter((f) => f.requires_review || f.level === 'CRITICAL').length ?? 0;
    const flagNotice =
      flagCount > 0 ? ` Auditor flagged ${flagCount} item(s) for review.` : '';
    setLiveAnnouncement(
      `Finalized in ${totalSec}s. ${codeCount} billing code(s) generated.${flagNotice}`
    );
    toastSuccess(`Finalized in ${totalSec}s.`);
  };

  const handleDownloadPdf = async () => {
    setPdfLoading(true);
    try {
      await generateReport({
        patientId,
        sessionId: sessionId || 'SESSION',
        date: new Date().toLocaleDateString('en-IN', {
          year: 'numeric',
          month: 'long',
          day: 'numeric',
        }),
        segments,
        result,
      });
    } finally {
      setPdfLoading(false);
    }
  };

  const workspacePhase: WorkspacePhase = isProcessing
    ? 'finalising'
    : isRecording
    ? recorderTelemetry.wsStatus === 'connected'
      ? 'transcribing'
      : 'recording'
    : result?.status === 'failed'
    ? 'failed'
    : result?.status === 'succeeded'
    ? 'done'
    : apiColdState === 'waking'
    ? 'cold_start'
    : 'idle';

  const wordTotal = countWords(segments);

  return (
    <div className="space-y-8">
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />

      {/* Workspace Header + Live Announcement Region + Anchor Jump Strip */}
      <div className="border-b border-ink pb-4 space-y-4">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <StatusChip
                variant={
                  workspacePhase === 'failed'
                    ? 'review'
                    : workspacePhase === 'done'
                    ? 'ok'
                    : workspacePhase === 'recording' ||
                      workspacePhase === 'transcribing' ||
                      workspacePhase === 'finalising'
                    ? 'active'
                    : 'neutral'
                }
                livePulse={
                  workspacePhase === 'recording' ||
                  workspacePhase === 'transcribing' ||
                  workspacePhase === 'finalising'
                }
                label={`State: ${workspacePhase.replace('_', ' ')}`}
              />
              {sessionId ? (
                <span className="font-mono text-micro text-ink-70">Session {sessionId}</span>
              ) : null}
            </div>

            <h1 className="text-h1 text-ink">Consultation workspace</h1>
          </div>

          <div className="flex flex-wrap items-center gap-3 shrink-0">
            {result && result.status !== 'failed' ? (
              <Button variant="primary" onClick={() => void handleDownloadPdf()} disabled={pdfLoading}>
                {pdfLoading ? 'Generating PDF…' : 'Download PDF report'}
              </Button>
            ) : null}
          </div>
        </div>

        {/* Designed Render free-tier cold-start status bar (Section 4.5) */}
        {apiColdState !== 'ready' ? (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 border border-ink bg-surface px-4 py-3"
          >
            <div className="flex flex-wrap items-center gap-3">
              <StatusChip
                variant={apiColdState === 'waking' ? 'active' : 'review'}
                livePulse={apiColdState === 'waking'}
                label={
                  apiColdState === 'waking'
                    ? `Waking the API · usually 40s · attempt ${coldAttempt}`
                    : 'API unreachable · cold start or offline'
                }
              />
            </div>
            <Button variant="secondary" size="sm" onClick={() => void probeApi(3)}>
              Retry check
            </Button>
          </div>
        ) : null}

        {/* WCAG 4.1.3 Polite Status Region + Section Quick Anchors */}
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border border-rule bg-surface px-4 py-2">
          <p
            role="status"
            aria-live="polite"
            className="font-mono text-meta text-ink"
            data-testid="consultation-live-status"
          >
            {liveAnnouncement}
          </p>

          <nav aria-label="Workspace sections" className="flex flex-wrap items-center gap-4 font-mono text-micro text-ink-70">
            <a href="#workspace-recording" className="hover:text-ink underline-offset-4 hover:underline">
              1. Recording
            </a>
            <a href="#workspace-transcript" className="hover:text-ink underline-offset-4 hover:underline">
              2. Transcript
            </a>
            <a href="#workspace-soap" className="hover:text-ink underline-offset-4 hover:underline">
              3. SOAP note
            </a>
            <a href="#workspace-billing" className="hover:text-ink underline-offset-4 hover:underline">
              4. Billing
            </a>
            <a href="#workspace-fhir" className="hover:text-ink underline-offset-4 hover:underline">
              5. FHIR
            </a>
          </nav>
        </div>
      </div>

      {/* Patient Intake Context (WCAG 3.3.7 carries entered state cleanly forward) */}
      <section aria-labelledby="heading-intake" className="border border-ink bg-surface p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
          <h2 id="heading-intake" className="text-h3 text-ink">
            Patient context
          </h2>

          <div className="flex items-center border border-ink bg-paper">
            <button
              type="button"
              onClick={() => {
                setPatientMode('new');
                if (!patientName.trim()) setPatientId(genPatientId());
              }}
              disabled={isRecording}
              className={`min-h-[36px] px-3 py-1 font-mono text-micro transition-colors duration-state ease-ui ${
                patientMode === 'new' ? 'bg-ink text-paper' : 'bg-paper text-ink-70 hover:text-ink'
              }`}
            >
              New patient
            </button>
            <button
              type="button"
              onClick={() => {
                setPatientMode('select');
                void fetchExistingPatients();
              }}
              disabled={isRecording}
              className={`min-h-[36px] px-3 py-1 font-mono text-micro border-l border-ink transition-colors duration-state ease-ui ${
                patientMode === 'select' ? 'bg-ink text-paper' : 'bg-paper text-ink-70 hover:text-ink'
              }`}
            >
              Registered
            </button>
          </div>
        </div>

        {patientMode === 'select' ? (
          <Field label="Select registered patient record" htmlFor="consult-existing-patient">
            {existingPatients.length === 0 ? (
              <p className="font-sans text-body text-ink-70 py-1">
                No registered patients returned. Switch to New patient to enter intake details.
              </p>
            ) : (
              <select
                id="consult-existing-patient"
                value={patientId}
                onChange={(e) => {
                  const pid = e.target.value;
                  setPatientId(pid);
                  const matched = existingPatients.find((p) => p.patient_id === pid);
                  if (matched) toastSuccess(`Selected ${matched.name || pid}`);
                }}
                disabled={isRecording}
                className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-sans text-body text-ink focus:border-ink"
              >
                <option value="">-- Choose patient record --</option>
                {existingPatients.map((p) => (
                  <option key={p.patient_id} value={p.patient_id}>
                    {p.patient_id} · {p.name || 'Anonymous'} · {p.gender || 'Unknown'} (
                    {p.age ? `${p.age} yrs` : 'Age N/A'})
                  </option>
                ))}
              </select>
            )}
          </Field>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Field label="Patient ID" required>
                <TextField
                  mono
                  value={patientId}
                  onChange={(e) => setPatientId(e.target.value)}
                  disabled={isRecording}
                  placeholder="PAT-XXXX"
                />
              </Field>
              <Field label="Full name" required>
                <TextField
                  value={patientName}
                  onChange={(e) => setPatientName(e.target.value)}
                  disabled={isRecording}
                  placeholder="Rohan Kulkarni"
                />
              </Field>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <Field label="Age">
                <TextField
                  type="number"
                  mono
                  value={patientAge}
                  onChange={(e) => setPatientAge(e.target.value)}
                  disabled={isRecording}
                  placeholder="34"
                />
              </Field>
              <Field label="Gender" htmlFor="consult-gender">
                <select
                  id="consult-gender"
                  value={patientGender}
                  onChange={(e) => setPatientGender(e.target.value)}
                  disabled={isRecording}
                  className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-sans text-body text-ink focus:border-ink"
                >
                  <option value="Male">Male</option>
                  <option value="Female">Female</option>
                  <option value="Other">Other</option>
                  <option value="Unknown">Unknown</option>
                </select>
              </Field>
              <Field label="Contact">
                <TextField
                  value={patientContact}
                  onChange={(e) => setPatientContact(e.target.value)}
                  disabled={isRecording}
                  placeholder="Phone or clinic extension"
                />
              </Field>
            </div>

            <Field label="Clinical intake notes">
              <TextField
                multiline
                rows={2}
                value={patientNotes}
                onChange={(e) => setPatientNotes(e.target.value)}
                disabled={isRecording}
                placeholder="Presenting complaint or baseline context…"
              />
            </Field>
          </div>
        )}
      </section>

      {/* 1. Recording state & 12-bar DOM level meter */}
      <section
        id="workspace-recording"
        aria-labelledby="heading-recording"
        className="border border-ink bg-surface p-4 space-y-4"
      >
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-rule pb-3">
          <div className="space-y-1">
            <h2 id="heading-recording" className="text-h2 text-ink">
              1. Recording and audio level
            </h2>
            <p className="font-sans text-meta text-ink-70">
              Captures 16 kHz mono PCM over WebSocket with 12-bar DOM scaleY monitoring
            </p>
          </div>

          <div className="flex items-center gap-2 min-w-0">
            <label htmlFor="consult-language" className="font-mono text-meta text-ink-70 shrink-0">
              Language
            </label>
            <select
              id="consult-language"
              value={activeLanguage}
              onChange={(e) => setActiveLanguage(e.target.value)}
              disabled={isRecording}
              className="w-full sm:w-auto min-h-[44px] rounded-control border border-rule bg-surface px-3 py-1 font-mono text-meta text-ink focus:border-ink"
            >
              <option value="auto">Auto-detect</option>
              <option value="en">English</option>
              <option value="hi">Hindi (हिन्दी)</option>
              <option value="es">Spanish</option>
            </select>
          </div>
        </div>

        <AudioRecorder
          sessionId={sessionId || 'pending'}
          patientId={patientId}
          onTranscriptChunk={handleTranscriptChunk}
          isRecording={isRecording}
          onToggleRecording={() => (isRecording ? handleStop() : handleStart())}
          language={activeLanguage}
          disabled={isProcessing}
          onTelemetryChange={setRecorderTelemetry}
        />

        {isRecording ? (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-3">
            <span className="font-mono text-micro text-ink-70">Active speaker override</span>
            <div className="flex flex-wrap items-center gap-2">
              {(['auto', 'Doctor', 'Patient'] as const).map((spk) => (
                <Button
                  key={spk}
                  type="button"
                  size="sm"
                  variant={activeSpeaker === spk ? 'primary' : 'secondary'}
                  onClick={() => setActiveSpeaker(spk)}
                >
                  {spk === 'auto' ? 'Auto-detect' : `Force ${spk}`}
                </Button>
              ))}
            </div>
          </div>
        ) : null}
      </section>

      {/* 2. Live Transcript (<ol>, speaker attribution, Swap speakers button, Finalize) */}
      <section
        id="workspace-transcript"
        aria-labelledby="heading-transcript"
        className="border border-ink bg-surface p-4 space-y-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
          <div className="space-y-1">
            <h2 id="heading-transcript" className="text-h2 text-ink">
              2. Live transcript
            </h2>
            <p className="font-mono text-micro text-ink-70 tabular-nums">
              {segments.length} turn{segments.length === 1 ? '' : 's'} · {wordTotal} word
              {wordTotal === 1 ? '' : 's'}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={handleSwapAllSpeakers}
              disabled={segments.length === 0}
            >
              <SwapIcon size={16} />
              <span>Swap speakers</span>
            </Button>

            <Button
              type="button"
              variant="primary"
              onClick={() => void handleFinalize(false)}
              disabled={segments.length === 0 || isRecording || isProcessing}
            >
              {isProcessing ? 'Finalising…' : 'Finalize consultation'}
            </Button>

            <Button
              type="button"
              variant="secondary"
              onClick={handleClear}
              disabled={isRecording || isProcessing}
            >
              Clear
            </Button>
          </div>
        </div>

        <SpeakerLabels segments={segments} />

        <LiveTranscript
          segments={segments}
          onEdit={handleEditTranscript}
          onToggleSpeaker={handleToggleSpeaker}
        />

        {result?.redacted_transcript ? (
          <details className="border border-rule bg-paper p-3">
            <summary className="cursor-pointer font-mono text-meta text-ink min-h-[32px] flex items-center">
              PII-redacted transcript sent to agents
            </summary>
            <p className="mt-2 font-mono text-meta text-ink-70 whitespace-pre-wrap">
              {result.redacted_transcript}
            </p>
          </details>
        ) : null}
      </section>

      {/* Pipeline Per-Step Execution & Timing Summary */}
      {(isProcessing || stepRows.length > 0 || result?.status === 'failed') && (
        <section
          aria-labelledby="heading-pipeline-steps"
          className="border border-ink bg-surface p-4 space-y-4"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="heading-pipeline-steps" className="text-h2 text-ink">
              Pipeline execution
            </h2>
            {totalTimingSummary ? (
              <span
                data-testid="finalize-timing-summary"
                className="font-mono text-meta text-ink tabular-nums"
              >
                {totalTimingSummary}
              </span>
            ) : null}
          </div>

          {stepRows.length > 0 ? (
            <Table regionLabel="Pipeline execution step timings">
              <TableCaption srOnly>
                Measured wall-clock timing per finalize execution step
              </TableCaption>
              <TableHead>
                <TableRow>
                  <TableHeaderCell>Stage</TableHeaderCell>
                  <TableHeaderCell>Detail</TableHeaderCell>
                  <TableHeaderCell>Status</TableHeaderCell>
                  <TableHeaderCell numeric>Elapsed</TableHeaderCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {stepRows.map((row) => (
                  <TableRow key={row.step}>
                    <TableCell mono className="font-medium whitespace-nowrap">
                      {row.step}
                    </TableCell>
                    <TableCell className="text-ink-70">{row.detail}</TableCell>
                    <TableCell>
                      <StatusChip
                        variant={
                          row.status === 'done'
                            ? 'ok'
                            : row.status === 'failed'
                            ? 'review'
                            : row.status === 'running'
                            ? 'active'
                            : 'neutral'
                        }
                        livePulse={row.status === 'running'}
                        label={row.status === 'failed' ? 'Failed · Requires review' : row.status}
                      />
                    </TableCell>
                    <TableCell numeric>{row.durationLabel}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : null}

          {result && result.status === 'failed' ? (
            <div role="alert" className="border border-accent bg-paper p-4 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-1">
                  <p className="flex items-center gap-2 font-sans text-h3 text-accent">
                    <WarningIcon size={18} />
                    <span>Finalization failed — Requires review</span>
                  </p>
                  <p className="font-sans text-body text-ink">
                    {(result.failure_reason && FAILURE_REASON_MESSAGES[result.failure_reason]) ||
                      'Consultation note generation halted safely without corrupting clinical output.'}
                  </p>
                </div>

                <Button
                  variant="primary"
                  onClick={() => void handleFinalize(true)}
                  disabled={isProcessing}
                >
                  Retry finalize
                </Button>
              </div>

              {result.raw_transcript ? (
                <div className="border border-rule bg-surface p-3 space-y-1">
                  <p className="font-mono text-micro text-ink-70">Preserved raw transcript</p>
                  <p className="font-sans text-meta text-ink whitespace-pre-wrap max-h-[180px] overflow-y-auto">
                    {result.raw_transcript}
                  </p>
                </div>
              ) : null}
            </div>
          ) : null}
        </section>
      )}

      {/* 3. Four SOAP Sections */}
      <div id="workspace-soap" className="scroll-mt-rail">
        <SOAPNote
          soap={result?.status !== 'failed' ? result?.soap ?? null : null}
          confidenceScore={result?.status !== 'failed' ? result?.confidence_score : undefined}
          isLoading={isProcessing}
        />
      </div>

      {/* 4. Safety Audit & ICD-10 Billing Table */}
      <div id="workspace-safety" className="scroll-mt-rail">
        <SafetyAlerts
          flags={result?.safety_flags || []}
          hasResult={Boolean(result && result.status !== 'failed')}
        />
      </div>

      <div id="workspace-billing" className="scroll-mt-rail">
        <BillingCodes codes={result?.status !== 'failed' ? result?.billing_codes || [] : []} />
      </div>

      {/* 5. Clinical Intents & FHIR R4 Bundle */}
      <div id="workspace-fhir" className="scroll-mt-rail">
        <FHIRActions
          sessionId={sessionId}
          intents={result?.status !== 'failed' ? result?.intents || [] : []}
          fhirBundle={result?.status !== 'failed' ? result?.fhir_bundle : null}
        />
      </div>
    </div>
  );
}
