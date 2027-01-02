'use client';

import React, { useEffect, useRef, useState } from 'react';
import Button from '@/components/ui/Button';
import TextField from '@/components/ui/TextField';
import type { SpeakerSegment } from '@/types';

interface LiveTranscriptProps {
  segments: SpeakerSegment[];
  onEdit?: (index: number, newText: string) => void;
  onToggleSpeaker?: (index: number) => void;
}

function formatTime(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const m = Math.floor(safe / 60).toString().padStart(2, '0');
  const s = (safe % 60).toString().padStart(2, '0');
  return `${m}:${s}`;
}

export default function LiveTranscript({
  segments,
  onEdit,
  onToggleSpeaker,
}: LiveTranscriptProps) {
  const scrollRef = useRef<HTMLOListElement>(null);
  // Pre-existing rows at mount stay static; only newly appended turns animate in once.
  const initialCountRef = useRef<number>(segments.length);
  if (segments.length === 0) {
    initialCountRef.current = 0;
  }
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [editText, setEditText] = useState('');

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [segments]);

  const handleStartEdit = (index: number, text: string) => {
    if (!onEdit) return;
    setEditingIndex(index);
    setEditText(text);
  };

  const handleCommitEdit = () => {
    if (editingIndex !== null && onEdit) {
      onEdit(editingIndex, editText);
    }
    setEditingIndex(null);
    setEditText('');
  };

  const handleCancelEdit = () => {
    setEditingIndex(null);
    setEditText('');
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleCommitEdit();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      handleCancelEdit();
    }
  };

  if (segments.length === 0) {
    return (
      <div className="border border-rule bg-paper p-6 text-center space-y-1">
        <p className="font-sans text-body text-ink">Waiting for audio</p>
        <p className="font-sans text-meta text-ink-70">
          Start recording to stream diarized consultation turns into this ordered transcript.
        </p>
      </div>
    );
  }

  return (
    <ol
      ref={scrollRef}
      aria-label="Consultation transcript turns"
      className="divide-y divide-rule border-t border-b border-rule max-h-[360px] overflow-y-auto bg-surface"
    >
      {segments.map((seg, i) => {
        const isDoctor = seg.speaker === 'Doctor';
        const isEditing = editingIndex === i;
        const isInterim = seg.is_final === false;
        const shouldAnimateEnter = i >= initialCountRef.current;

        return (
          <li
            key={i}
            className={`cura-transcript-turn ${
              shouldAnimateEnter ? 'cura-transcript-turn-enter' : ''
            } px-4 py-3 transition-colors duration-state ease-ui hover:bg-paper`.trim()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-3 min-w-0">
                <button
                  type="button"
                  onClick={() => onToggleSpeaker?.(i)}
                  disabled={!onToggleSpeaker}
                  aria-label={`Toggle speaker for segment ${i + 1}, currently ${seg.speaker}`}
                  className={`min-h-[32px] min-w-[44px] border px-2 py-1 font-mono text-micro transition-colors duration-state ease-ui ${
                    isDoctor
                      ? 'border-ink bg-ink text-paper hover:bg-ink-70'
                      : 'border-ink bg-paper text-ink hover:bg-surface'
                  } disabled:cursor-default`}
                >
                  <strong>{seg.speaker}</strong>
                </button>

                <time
                  dateTime={`PT${Math.max(0, Math.floor(seg.start_time))}S`}
                  className="font-mono text-micro text-ink-55 tabular-nums"
                >
                  {formatTime(seg.start_time)}
                </time>

                {isInterim ? (
                  <span className="font-mono text-micro text-ink-55">(interim)</span>
                ) : null}
              </div>

              {onEdit && !isEditing ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => handleStartEdit(i, seg.text)}
                  aria-label={`Edit transcript line ${i + 1}`}
                >
                  Edit
                </Button>
              ) : null}
            </div>

            <div className="mt-2">
              {isEditing ? (
                <div className="space-y-2">
                  <label htmlFor={`edit-segment-${i}`} className="sr-only">
                    Edit transcript segment {i + 1}
                  </label>
                  <TextField
                    id={`edit-segment-${i}`}
                    value={editText}
                    onChange={(e) => setEditText(e.target.value)}
                    onKeyDown={handleKeyDown}
                    autoFocus
                  />
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="primary" onClick={handleCommitEdit}>
                      Save
                    </Button>
                    <Button size="sm" variant="secondary" onClick={handleCancelEdit}>
                      Cancel
                    </Button>
                  </div>
                </div>
              ) : (
                <p
                  className={`font-sans text-body leading-relaxed ${
                    isInterim ? 'text-ink-70' : 'text-ink'
                  }`}
                >
                  {seg.text}
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
