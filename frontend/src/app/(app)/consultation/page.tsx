'use client';

import React, { useState, useCallback, useRef, useEffect } from 'react';
import AudioRecorder from '@/components/consultation/AudioRecorder';
import LiveTranscript from '@/components/consultation/LiveTranscript';
import SpeakerLabels from '@/components/consultation/SpeakerLabels';
import SOAPNote from '@/components/clinical/SOAPNote';
import BillingCodes from '@/components/clinical/BillingCodes';
import FHIRActions from '@/components/clinical/FHIRActions';
import SafetyAlerts from '@/components/clinical/SafetyAlerts';
import Button from '@/components/ui/Button';
import { ToastContainer } from '@/components/ui/Toast';
import { API_BASE_URL, API_V1 } from '@/lib/constants';
import { authFetch } from '@/lib/authClient';
import { useToast } from '@/hooks/useToast';
import { generateReport } from '@/lib/generateReport';
import type {
  SpeakerSegment,
  TranscriptChunk,
  ConsultationResult,
  FailureReason,
} from '@/types';

type View = 'record' | 'results';

const FAILURE_REASON_MESSAGES: Record<FailureReason, string> = {
  llm_unavailable: 'The clinical AI service is temporarily unavailable. Your transcript is preserved below — please retry.',
  llm_timeout: 'The clinical AI service timed out before finishing the SOAP note. Your transcript is preserved below — please retry.',
  invalid_model_output: 'The AI returned an unreadable note structure. Your transcript is preserved below — please retry.',
  transcription_empty: 'No spoken transcript text was captured to summarize.',
};

function genIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `cura-idem-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function genPatientId() {
  return `PAT-${Math.floor(1000 + Math.random() * 9000)}`;
}

export default function ConsultationPage() {
  const [patientId, setPatientId] = useState(() => genPatientId());
  const [sessionId, setSessionId] = useState('');
  const [isRecording, setIsRecording] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [segments, setSegments] = useState<SpeakerSegment[]>([]);
  const [result, setResult] = useState<ConsultationResult | null>(null);
  const [view, setView] = useState<View>('record');
  const [pdfLoading, setPdfLoading] = useState(false);
  const [processingStage, setProcessingStage] = useState('');
  const segmentCounterRef = useRef(0);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const idempotencyKeyRef = useRef('');
  const isMountedRef = useRef(true);
  const { toasts, dismissToast, success: toastSuccess, error: toastError } = useToast();

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  // Patient Registration Details Mode & Fields
  const [patientMode, setPatientMode] = useState<'select' | 'new'>('new');
  const [existingPatients, setExistingPatients] = useState<any[]>([]);
  const [patientName, setPatientName] = useState('');
  const [patientAge, setPatientAge] = useState('');
  const [patientGender, setPatientGender] = useState('Unknown');
  const [patientContact, setPatientContact] = useState('');
  const [patientNotes, setPatientNotes] = useState('');
  const [activeLanguage, setActiveLanguage] = useState('auto');
  const [activeSpeaker, setActiveSpeaker] = useState<'auto' | 'Doctor' | 'Patient'>('auto');

  const fetchExistingPatients = async () => {
    try {
      const res = await authFetch(`${API_V1}/patients?limit=100`);
      if (res.ok) {
        setExistingPatients(await res.json());
      }
    } catch (err) {
      console.error('Failed to load patients list:', err);
    }
  };

  useEffect(() => {
    fetchExistingPatients();
  }, []);

  // Auto-scroll transcript container to bottom when new segments are added
  useEffect(() => {
    if (scrollContainerRef.current) {
      scrollContainerRef.current.scrollTop = scrollContainerRef.current.scrollHeight;
    }
  }, [segments]);

  const genSessionId = () => `session-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

  // Called by AudioRecorder when WebSocket delivers a transcript chunk
  const handleTranscriptChunk = useCallback((chunk: TranscriptChunk) => {
    let resolvedSpeaker = chunk.speaker || 'Doctor';
    if (activeSpeaker !== 'auto') {
      resolvedSpeaker = activeSpeaker;
    }

    const newSeg: SpeakerSegment = {
      speaker: resolvedSpeaker,
      text: chunk.text,
      start_time: chunk.timestamp,
      end_time: chunk.timestamp + 1,
      is_final: chunk.is_final,
    };

    if (chunk.is_final) {
      // Final result: replace the last interim segment (if any) with the final version
      segmentCounterRef.current += 1;
      setSegments((prev) => {
        // If the last segment was interim (not final), replace it
        if (prev.length > 0 && !prev[prev.length - 1].is_final) {
          return [...prev.slice(0, -1), newSeg];
        }
        // Otherwise just append
        return [...prev, newSeg];
      });
    } else {
      // Interim result: update the last segment in-place for instant visual feedback
      setSegments((prev) => {
        if (prev.length > 0 && !prev[prev.length - 1].is_final) {
          // Replace the last interim segment with the updated interim
          return [...prev.slice(0, -1), newSeg];
        }
        // First interim for a new utterance — append it
        return [...prev, newSeg];
      });
    }
  }, [activeSpeaker]);

  const handleStart = () => {
    const sid = genSessionId();
    setSessionId(sid);
    setIsRecording(true);
    // If starting a brand new consultation after a previous finalized one,
    // clear the segments and generate a new Patient ID automatically if in 'new' mode.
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
    setResult(null);
    setView('record');
    segmentCounterRef.current = 0;
  };

  const handleStop = () => {
    setIsRecording(false);
  };

  const handleClear = () => {
    setIsRecording(false);
    setSegments([]);
    setResult(null);
    setSessionId('');
    idempotencyKeyRef.current = '';
    if (patientMode === 'new') {
      setPatientId(genPatientId());
      setPatientName('');
      setPatientAge('');
      setPatientGender('Unknown');
      setPatientContact('');
      setPatientNotes('');
    }
    setView('record');
    segmentCounterRef.current = 0;
  };

  const handleEditTranscript = (index: number, newText: string) => {
    setSegments((prev) => prev.map((s, i) => (i === index ? { ...s, text: newText } : s)));
  };

  const handleToggleSpeaker = (index: number) => {
    setSegments((prev) =>
      prev.map((s, i) =>
        i === index
          ? { ...s, speaker: s.speaker === 'Doctor' ? 'Patient' : 'Doctor' }
          : s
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
    toastSuccess('Swapped all speakers (Doctor ↔ Patient)!');
  };

  const handleFinalize = async (forceNewAttempt = false) => {
    if (segments.length === 0) {
      toastError('Cannot finalize: No transcription segments captured yet.');
      return;
    }

    // Client-side intake form validation
    if (patientMode === 'new') {
      if (!patientName.trim()) {
        toastError("Please enter the patient's Full Name before finalizing.");
        return;
      }
      if (!patientId.trim()) {
        toastError('Please provide a valid Patient ID.');
        return;
      }
      if (patientAge && (isNaN(parseInt(patientAge)) || parseInt(patientAge) <= 0)) {
        toastError('Please enter a valid age greater than 0.');
        return;
      }
    } else {
      if (!patientId || patientId === '') {
        toastError('Please choose a registered patient context before finalizing.');
        return;
      }
    }

    setIsProcessing(true);
    setView('results');
    setProcessingStage('Scribe');

    if (forceNewAttempt || !idempotencyKeyRef.current) {
      idempotencyKeyRef.current = genIdempotencyKey();
    }
    const finalSessionId = forceNewAttempt || !sessionId ? genSessionId() : sessionId;
    if (finalSessionId !== sessionId) {
      setSessionId(finalSessionId);
    }

    const stageTimer = setInterval(() => {
      setProcessingStage((prev) => {
        if (prev === 'Scribe') return 'Auditor';
        if (prev === 'Auditor') return 'Billing';
        return prev;
      });
    }, 3000);

    try {
      const transcript = segments.map((s) => `${s.speaker}: ${s.text}`).join('\n');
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
          patient_age: patientMode === 'new' && patientAge ? parseInt(patientAge) : undefined,
          patient_gender: patientMode === 'new' ? patientGender : undefined,
          patient_contact: patientMode === 'new' ? patientContact : undefined,
          patient_notes: patientMode === 'new' ? patientNotes : undefined,
        }),
      });

      if (!res.ok) {
        const errorText = await res.text();
        console.error('Finalize error:', res.status, errorText);
        toastError(`Finalization failed: ${res.status === 401 ? 'Authentication required' : 'Server error. Please try again.'}`);
        return;
      }

      const payload = await res.json();

      // Synchronous result path (backward compatible)
      if (!payload.status_url) {
        idempotencyKeyRef.current = '';
        setResult(payload);
        if (payload.status === 'failed') {
          toastError(
            (payload.failure_reason && FAILURE_REASON_MESSAGES[payload.failure_reason as FailureReason]) ||
              'Consultation processing failed.'
          );
        } else {
          toastSuccess('Consultation finalized successfully!');
          fetchExistingPatients();
        }
        return;
      }

      // Async 202 polling path
      const statusUrl = payload.status_url.startsWith('http')
        ? payload.status_url
        : `${API_BASE_URL}${payload.status_url}`;
      const maxPolls = 60;
      for (let i = 0; i < maxPolls; i++) {
        if (!isMountedRef.current) return;
        await new Promise((r) => setTimeout(r, 1500));
        if (!isMountedRef.current) return;
        const pollRes = await authFetch(statusUrl);
        if (!pollRes.ok) continue;
        const pollData: ConsultationResult = await pollRes.json();
        if (pollData.status === 'queued' || pollData.status === 'running') {
          continue;
        }
        idempotencyKeyRef.current = '';
        setResult(pollData);
        if (pollData.status === 'failed') {
          toastError(
            (pollData.failure_reason && FAILURE_REASON_MESSAGES[pollData.failure_reason]) ||
              'Consultation processing failed.'
          );
        } else {
          toastSuccess('Consultation finalized successfully!');
          fetchExistingPatients();
        }
        return;
      }

      toastError('Processing is taking longer than expected. Check Consultation History shortly or retry.');
    } catch (err) {
      console.error('Finalize network error:', err);
      toastError('Network error. Click Finalize again to retry safely.');
    } finally {
      clearInterval(stageTimer);
      setIsProcessing(false);
      setProcessingStage('');
    }
  };

  const handleDownloadPdf = async () => {
    setPdfLoading(true);
    try {
      await generateReport({
        patientId,
        sessionId: sessionId || 'SESSION',
        date: new Date().toLocaleDateString('en-IN', { year: 'numeric', month: 'long', day: 'numeric' }),
        segments,
        result,
      });
    } catch (err) { console.error('PDF error:', err); }
    finally { setPdfLoading(false); }
  };

  return (
    <div className="space-y-6">
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />

      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-ink pb-4">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setView('record')}
            className={`min-h-[44px] px-4 py-2 border font-sans text-meta font-medium transition-colors duration-state ease-ui ${
              view === 'record'
                ? 'border-ink bg-ink text-paper'
                : 'border-rule bg-surface text-ink-70 hover:text-ink hover:border-ink'
            }`}
          >
            Recording
          </button>
          <button
            type="button"
            onClick={() => setView('results')}
            className={`min-h-[44px] px-4 py-2 border font-sans text-meta font-medium transition-colors duration-state ease-ui ${
              view === 'results'
                ? 'border-ink bg-ink text-paper'
                : 'border-rule bg-surface text-ink-70 hover:text-ink hover:border-ink'
            }`}
          >
            Results{result ? ' (ready)' : ''}
          </button>
        </div>

        <div className="flex items-center gap-3">
          {segments.length > 0 ? (
            <span className="font-mono text-meta text-ink-70 tabular-nums">
              {segments.length} segments
            </span>
          ) : null}
          {view === 'results' && result ? (
            <Button variant="primary" size="sm" onClick={handleDownloadPdf} disabled={pdfLoading}>
              {pdfLoading ? 'Generating…' : 'Download PDF Report'}
            </Button>
          ) : null}
        </div>
      </div>

      {/* Recording view */}
      {view === 'record' && (
        <div className="space-y-6">
          {/* Patient Selection & Registration Form */}
          <div className="border border-ink bg-surface p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
              <span className="font-mono text-meta font-medium text-ink">Patient information</span>
              <div className="flex items-center border border-ink bg-paper">
                <button
                  type="button"
                  onClick={() => {
                    setPatientMode('new');
                    setPatientId(genPatientId());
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
                    fetchExistingPatients();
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
              <div className="space-y-2">
                <label
                  htmlFor="consult-existing-patient"
                  className="block font-sans text-meta font-medium text-ink"
                >
                  Select active patient record
                </label>
                {existingPatients.length === 0 ? (
                  <p className="font-sans text-body text-ink-70 py-1">
                    No patients registered yet. Switch to New patient above.
                  </p>
                ) : (
                  <select
                    id="consult-existing-patient"
                    value={patientId}
                    onChange={(e) => {
                      const pid = e.target.value;
                      setPatientId(pid);
                      const matched = existingPatients.find((p) => p.patient_id === pid);
                      if (matched) {
                        toastSuccess(`Loaded context for ${matched.name || pid}`);
                      }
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
              </div>
            ) : (
              <div className="space-y-4">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="space-y-1">
                    <label
                      htmlFor="consult-patient-id"
                      className="block font-sans text-meta font-medium text-ink"
                    >
                      Patient ID
                    </label>
                    <input
                      id="consult-patient-id"
                      type="text"
                      value={patientId}
                      onChange={(e) => setPatientId(e.target.value)}
                      disabled={isRecording}
                      className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-mono text-meta text-ink focus:border-ink"
                      placeholder="PAT-XXXX"
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="consult-patient-name"
                      className="block font-sans text-meta font-medium text-ink"
                    >
                      Full name
                    </label>
                    <input
                      id="consult-patient-name"
                      type="text"
                      value={patientName}
                      onChange={(e) => setPatientName(e.target.value)}
                      disabled={isRecording}
                      className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-sans text-body text-ink focus:border-ink"
                      placeholder="Rohan Kulkarni"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  <div className="space-y-1">
                    <label
                      htmlFor="consult-patient-age"
                      className="block font-sans text-meta font-medium text-ink"
                    >
                      Age
                    </label>
                    <input
                      id="consult-patient-age"
                      type="number"
                      value={patientAge}
                      onChange={(e) => setPatientAge(e.target.value)}
                      disabled={isRecording}
                      className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-mono text-meta text-ink focus:border-ink"
                      placeholder="35"
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="consult-patient-gender"
                      className="block font-sans text-meta font-medium text-ink"
                    >
                      Gender
                    </label>
                    <select
                      id="consult-patient-gender"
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
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="consult-patient-contact"
                      className="block font-sans text-meta font-medium text-ink"
                    >
                      Contact details
                    </label>
                    <input
                      id="consult-patient-contact"
                      type="text"
                      value={patientContact}
                      onChange={(e) => setPatientContact(e.target.value)}
                      disabled={isRecording}
                      className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-sans text-body text-ink focus:border-ink"
                      placeholder="Phone or clinic email"
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor="consult-patient-notes"
                    className="block font-sans text-meta font-medium text-ink"
                  >
                    Clinical intake notes
                  </label>
                  <textarea
                    id="consult-patient-notes"
                    value={patientNotes}
                    onChange={(e) => setPatientNotes(e.target.value)}
                    disabled={isRecording}
                    className="w-full min-h-[64px] rounded-control border border-rule bg-surface px-3 py-2 font-sans text-body text-ink focus:border-ink resize-y"
                    placeholder="Presenting complaints, duration, or relevant background…"
                  />
                </div>
              </div>
            )}

            {sessionId ? (
              <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-meta text-ink-70 border-t border-rule pt-3">
                <span>Patient: {patientId}</span>
                <span>Session: {sessionId.slice(0, 20)}…</span>
              </div>
            ) : null}
          </div>

          {/* Audio Recorder container */}
          <div className="border border-ink bg-surface p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
              <div>
                <h2 className="font-mono text-meta font-medium text-ink">Live capture</h2>
                <p className="font-sans text-meta text-ink-70">
                  Streams 16 kHz mono PCM over WebSocket to Deepgram / Whisper
                </p>
              </div>

              <div className="flex items-center gap-2">
                <label htmlFor="consult-language" className="font-mono text-meta text-ink-70">
                  Language
                </label>
                <select
                  id="consult-language"
                  value={activeLanguage}
                  onChange={(e) => setActiveLanguage(e.target.value)}
                  disabled={isRecording}
                  className="min-h-[44px] rounded-control border border-rule bg-surface px-3 py-1 font-mono text-meta text-ink focus:border-ink"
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
            />

            {isRecording && (
              <div className="flex flex-col items-center gap-2 pt-4 border-t border-rule">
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
            )}
          </div>

          {segments.length > 0 && <SpeakerLabels segments={segments} />}

          {(segments.length > 0 || isRecording) && (
            <div className="border border-ink bg-surface p-6 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-rule pb-3">
                <div className="flex items-center gap-3">
                  <h2 className="font-mono text-meta font-medium text-ink">Live transcript</h2>
                  {segments.length > 0 ? (
                    <Button type="button" variant="secondary" size="sm" onClick={handleSwapAllSpeakers}>
                      Swap speakers
                    </Button>
                  ) : null}
                </div>
                <span className="font-mono text-meta text-ink-70 tabular-nums">
                  {segments.length} segments
                </span>
              </div>
              <div ref={scrollContainerRef} className="max-h-[320px] overflow-y-auto">
                <LiveTranscript
                  segments={segments}
                  onEdit={handleEditTranscript}
                  onToggleSpeaker={handleToggleSpeaker}
                />
              </div>
            </div>
          )}

          {segments.length === 0 && !isRecording && (
            <div className="border border-rule bg-surface p-8 text-center space-y-1">
              <p className="font-sans text-body text-ink font-medium">Ready to record</p>
              <p className="font-sans text-meta text-ink-70">
                Start recording to stream audio in real time for live diarized transcription.
              </p>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 border border-ink bg-surface px-4 py-3">
            {!isRecording ? (
              <Button variant="primary" onClick={handleStart} disabled={isProcessing}>
                Start recording
              </Button>
            ) : (
              <Button variant="danger" onClick={handleStop}>
                Stop recording
              </Button>
            )}

            <div className="flex items-center gap-2">
              <Button
                variant="primary"
                onClick={() => handleFinalize(false)}
                disabled={segments.length === 0 || isRecording || isProcessing}
              >
                {isProcessing ? 'Processing…' : 'Finalize'}
              </Button>
              <Button
                variant="secondary"
                onClick={handleClear}
                disabled={isRecording || isProcessing}
              >
                Clear
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Results view */}
      {view === 'results' && (
        <div className="space-y-6 pb-8">
          {isProcessing && (
            <div className="border border-ink bg-surface p-8 text-center space-y-4">
              <p role="status" aria-live="polite" className="font-mono text-meta text-ink">
                Processing consultation pipeline…
              </p>
              <div className="flex flex-wrap justify-center gap-6">
                {['Scribe', 'Auditor', 'Billing'].map((stage) => (
                  <span
                    key={stage}
                    className={`font-mono text-meta ${
                      processingStage === stage ? 'text-ink underline underline-offset-4 font-medium' : 'text-ink-55'
                    }`}
                  >
                    {stage}
                  </span>
                ))}
              </div>
              <p className="font-mono text-micro text-ink-55">
                Transcript -&gt; SOAP Note -&gt; Clinical Audit -&gt; Billing Codes -&gt; FHIR Bundle
              </p>
            </div>
          )}

          {!isProcessing && !result && (
            <div className="border border-rule bg-surface p-8 text-center space-y-3">
              <p className="font-sans text-body text-ink-70">
                No finalized note yet. Record a consultation and select Finalize.
              </p>
              <Button variant="secondary" onClick={() => setView('record')}>
                Go to recording
              </Button>
            </div>
          )}

          {result && result.status === 'failed' && (
            <div className="border border-accent bg-surface p-6 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-1">
                  <p className="font-sans text-h3 text-accent">
                    Consultation note could not be generated — Requires review
                  </p>
                  <p className="font-sans text-body text-ink-70">
                    {(result.failure_reason && FAILURE_REASON_MESSAGES[result.failure_reason]) ||
                      'Clinical note generation failed safely without modifying clinical data.'}
                  </p>
                </div>
                <Button variant="primary" onClick={() => handleFinalize(true)} disabled={isProcessing}>
                  Retry finalize
                </Button>
              </div>
              {result.raw_transcript ? (
                <div className="border border-rule bg-paper p-4 space-y-2">
                  <p className="font-mono text-meta font-medium text-ink">Preserved raw transcript</p>
                  <p className="font-sans text-body text-ink-70 whitespace-pre-wrap max-h-[200px] overflow-y-auto">
                    {result.raw_transcript}
                  </p>
                </div>
              ) : null}
              <Button variant="secondary" onClick={() => setView('record')}>
                Back to recording
              </Button>
            </div>
          )}

          {result && result.status !== 'failed' && (
            <>
              <div className="border border-ink bg-surface px-6 py-4 flex flex-wrap items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-6 font-mono text-meta text-ink">
                  <span>Patient: {patientId}</span>
                  <span>Segments: {segments.length}</span>
                  <span>Score: {result.confidence_score}%</span>
                </div>
                <Button variant="secondary" size="sm" onClick={() => setView('record')}>
                  Back to recording
                </Button>
              </div>

              <SOAPNote soap={result.soap} confidenceScore={result.confidence_score} isLoading={false} />
              <SafetyAlerts flags={result.safety_flags || []} />
              <BillingCodes codes={result.billing_codes || []} />
              <FHIRActions sessionId={sessionId} intents={result.intents || []} fhirBundle={result.fhir_bundle} />

              <div className="border border-ink bg-surface p-6 flex flex-wrap items-center justify-between gap-4">
                <div className="space-y-1">
                  <p className="font-sans text-h3 text-ink">Clinical report</p>
                  <p className="font-sans text-meta text-ink-70">
                    Export SOAP note, ICD-10 candidates, and structured summary to PDF
                  </p>
                </div>
                <Button variant="primary" onClick={handleDownloadPdf} disabled={pdfLoading}>
                  {pdfLoading ? 'Generating…' : 'Download PDF'}
                </Button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
