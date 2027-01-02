import React from 'react';
import type { SpeakerSegment } from '@/types';

interface SpeakerLabelsProps {
  segments: SpeakerSegment[];
}

export default function SpeakerLabels({ segments }: SpeakerLabelsProps) {
  if (segments.length === 0) return null;

  const speakerCounts = segments.reduce<Record<string, number>>((acc, seg) => {
    const key = seg.speaker || 'Unknown';
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});

  return (
    <div
      aria-label="Speaker turn counts"
      className="flex flex-wrap items-center gap-3 border-t border-b border-rule bg-paper px-3 py-2"
    >
      <span className="font-mono text-micro text-ink-55">Speakers:</span>
      {Object.entries(speakerCounts).map(([speaker, count]) => (
        <span
          key={speaker}
          className="inline-flex items-center gap-2 border border-rule bg-surface px-2 py-1 font-mono text-micro text-ink tabular-nums"
        >
          <span className="font-medium">{speaker}</span>
          <span className="text-ink-70">{count}</span>
        </span>
      ))}
    </div>
  );
}
