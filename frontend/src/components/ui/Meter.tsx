'use client';

import React, { useEffect, useState } from 'react';

export interface MeterProps {
  levels?: number[];
  active: boolean;
  paused?: boolean;
  reducedMotion?: boolean;
  label?: string;
  className?: string;
}

const BAR_COUNT = 12;
const STATIC_IDLE_LEVEL = 0.14;
const STATIC_REDUCED_LEVEL = 0.38;

function sampleToTwelveBars(levels: number[]): number[] {
  if (!levels || levels.length === 0) {
    return Array.from({ length: BAR_COUNT }, () => STATIC_IDLE_LEVEL);
  }
  const bars: number[] = [];
  for (let i = 0; i < BAR_COUNT; i++) {
    const start = Math.floor((i * levels.length) / BAR_COUNT);
    const end = Math.max(start + 1, Math.floor(((i + 1) * levels.length) / BAR_COUNT));
    let sum = 0;
    for (let j = start; j < end && j < levels.length; j++) {
      sum += levels[j] ?? 0;
    }
    const avg = sum / Math.max(1, Math.min(end, levels.length) - start);
    bars.push(Math.max(STATIC_IDLE_LEVEL, Math.min(1, avg)));
  }
  return bars;
}

export function Meter({
  levels = [],
  active,
  paused = false,
  reducedMotion,
  label = 'Microphone input level',
  className = '',
}: MeterProps) {
  const [osReducedMotion, setOsReducedMotion] = useState(false);

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    setOsReducedMotion(mq.matches);
    const onChange = (e: MediaQueryListEvent) => setOsReducedMotion(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const isReduced = reducedMotion ?? osReducedMotion;
  const liveBars = sampleToTwelveBars(levels);

  const displayedBars =
    !active || paused
      ? Array.from({ length: BAR_COUNT }, () => STATIC_IDLE_LEVEL)
      : isReduced
      ? Array.from({ length: BAR_COUNT }, () => STATIC_REDUCED_LEVEL)
      : liveBars;

  const peakPct = !active || paused ? 0 : Math.round(Math.max(...displayedBars) * 100);
  const stateLabel = !active ? 'Idle' : paused ? 'Paused' : 'Live';

  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={peakPct}
      aria-valuetext={`${stateLabel}, ${peakPct}% peak input`}
      data-active={active ? 'true' : 'false'}
      data-reduced-motion={isReduced ? 'true' : 'false'}
      className={`inline-flex items-center gap-3 border border-rule bg-surface px-3 py-2 ${className}`.trim()}
    >
      <div className="flex items-end gap-1 h-8" aria-hidden="true">
        {displayedBars.map((barVal, idx) => (
          <span
            key={idx}
            data-testid="meter-bar"
            className="w-[4px] h-8 bg-ink origin-bottom"
            style={{
              transform: `scaleY(${barVal.toFixed(3)})`,
            }}
          />
        ))}
      </div>
      <span className="font-mono text-micro text-ink-70 tabular-nums min-w-[48px] text-right">
        {stateLabel} · {String(peakPct).padStart(2, '0')}%
      </span>
    </div>
  );
}

export default Meter;
