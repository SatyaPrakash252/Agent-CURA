'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import Button from '@/components/ui/Button';
import Meter from '@/components/ui/Meter';
import StatusChip from '@/components/ui/StatusChip';
import { MicIcon, WarningIcon } from '@/components/icons';
import { useAudioRecorder } from '@/hooks/useAudioRecorder';
import { useWebSocket } from '@/hooks/useWebSocket';
import { authFetch } from '@/lib/authClient';
import { API_BASE_URL } from '@/lib/constants';
import type { TranscriptChunk } from '@/types';

export interface RecorderTelemetry {
  wsStatus: string;
  sttEngine: string;
  elapsedSeconds: number;
  permissionState: string;
  uploadState: 'idle' | 'uploading' | 'uploaded' | 'error';
}

interface AudioRecorderProps {
  sessionId: string;
  patientId: string;
  onTranscriptChunk: (chunk: TranscriptChunk) => void;
  isRecording: boolean;
  onToggleRecording: () => void;
  language?: string;
  disabled?: boolean;
  onTelemetryChange?: (telemetry: RecorderTelemetry) => void;
}

function formatDuration(totalSeconds: number): string {
  const mins = Math.floor(totalSeconds / 60).toString().padStart(2, '0');
  const secs = (totalSeconds % 60).toString().padStart(2, '0');
  return `${mins}:${secs}`;
}

export default function AudioRecorder({
  sessionId,
  patientId,
  onTranscriptChunk,
  isRecording,
  onToggleRecording,
  language,
  disabled = false,
  onTelemetryChange,
}: AudioRecorderProps) {
  const { status, sttEngine, sendAudio, sendControl, connect, disconnect } = useWebSocket({
    sessionId,
    onTranscriptChunk,
    language,
  });

  const onChunk = useCallback(
    (d: ArrayBuffer) => {
      if (status === 'connected') sendAudio(d);
    },
    [status, sendAudio]
  );

  const { startRecording, stopRecording, waveformData, error, permissionState } =
    useAudioRecorder({ sendAudio: onChunk });

  const [elapsed, setElapsed] = useState(0);
  const [uploadState, setUploadState] = useState<'idle' | 'uploading' | 'uploaded' | 'error'>(
    'idle'
  );
  const [uploadNote, setUploadNote] = useState('');
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    if (isRecording && sessionId) {
      connect();
    } else {
      const timer = setTimeout(() => {
        disconnect();
      }, 1000);
      return () => clearTimeout(timer);
    }
  }, [isRecording, sessionId, connect, disconnect]);

  useEffect(() => {
    if (isRecording) {
      setElapsed(0);
      setUploadState('idle');
      setUploadNote('');
      timerRef.current = setInterval(() => setElapsed((prev) => prev + 1), 1000);
    } else if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [isRecording]);

  useEffect(() => {
    onTelemetryChange?.({
      wsStatus: status,
      sttEngine,
      elapsedSeconds: elapsed,
      permissionState,
      uploadState,
    });
  }, [status, sttEngine, elapsed, permissionState, uploadState, onTelemetryChange]);

  const handleToggle = async () => {
    if (!isRecording) {
      await startRecording();
      onToggleRecording();
      return;
    }

    if (status === 'connected') {
      sendControl('stop', { patient_id: patientId });
    }
    const audioBlob = stopRecording();
    onToggleRecording();

    if (audioBlob && audioBlob.size > 0 && sessionId && sessionId !== 'pending') {
      setUploadState('uploading');
      setUploadNote('Uploading consultation WAV…');
      try {
        const formData = new FormData();
        formData.append('file', audioBlob, 'consultation.wav');
        formData.append('patient_id', patientId);
        const uploadResp = await authFetch(
          `${API_BASE_URL}/api/v1/transcribe/upload-audio/${sessionId}`,
          { method: 'POST', body: formData }
        );
        if (uploadResp.ok) {
          setUploadState('uploaded');
          setUploadNote(`Audio uploaded (${Math.round(audioBlob.size / 1024)} KB)`);
        } else {
          setUploadState('error');
          setUploadNote(`Audio upload rejected (${uploadResp.status})`);
        }
      } catch {
        setUploadState('error');
        setUploadNote('Audio upload failed; live transcript preserved.');
      }
    }
  };

  const sttLabel =
    sttEngine === 'reconnecting'
      ? 'Reconnecting'
      : sttEngine === 'whisper'
      ? 'Whisper fallback'
      : 'Deepgram Nova';

  const statusChip = isRecording
    ? sttEngine === 'reconnecting'
      ? { variant: 'review' as const, label: 'Reconnecting STT · Requires review', pulse: false }
      : { variant: 'active' as const, label: 'Recording · transcribing', pulse: false }
    : error || uploadState === 'error'
    ? { variant: 'review' as const, label: 'Audio warning · Requires review', pulse: false }
    : { variant: 'neutral' as const, label: 'Standby · ready', pulse: false };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-4 border border-rule bg-paper p-4">
        <div className="flex flex-wrap items-center gap-3 min-w-0">
          <StatusChip
            variant={statusChip.variant}
            livePulse={statusChip.pulse}
            label={statusChip.label}
          />
          <time
            dateTime={`PT${elapsed}S`}
            className="font-mono text-h3 text-ink tabular-nums"
          >
            {formatDuration(elapsed)}
          </time>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Meter
            levels={waveformData}
            active={isRecording}
            label="Microphone input level"
          />
          <Button
            variant={isRecording ? 'secondary' : 'primary'}
            onClick={() => void handleToggle()}
            disabled={disabled && !isRecording}
          >
            <MicIcon size={16} />
            <span>{isRecording ? 'Stop recording' : 'Start recording'}</span>
          </Button>
        </div>
      </div>

      {/* Reconnecting alert */}
      {isRecording && sttEngine === 'reconnecting' ? (
        <div
          role="status"
          className="flex items-start gap-2 border border-accent bg-surface px-3 py-2 font-mono text-meta text-accent"
        >
          <WarningIcon size={16} className="shrink-0 mt-px" />
          <span>STT stream reconnecting — audio capture continues locally.</span>
        </div>
      ) : null}

      {/* Telemetry footer */}
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-micro text-ink-70">
        <div className="flex flex-wrap items-center gap-4">
          <span>MIC: {permissionState === 'granted' ? 'granted' : permissionState}</span>
          <span>WS: {status}</span>
          <span>STT: {sttLabel}</span>
        </div>
        {uploadNote ? <span>{uploadNote}</span> : null}
      </div>

      {error ? (
        <div
          role="alert"
          className="flex items-start gap-2 border border-accent bg-surface p-3 font-sans text-meta text-accent"
        >
          <WarningIcon size={16} className="shrink-0 mt-px" />
          <span>{error}</span>
        </div>
      ) : null}
    </div>
  );
}
