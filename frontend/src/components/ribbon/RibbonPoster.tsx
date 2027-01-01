import React from 'react';

export interface RibbonPosterProps {
  wordCount: number;
  durationSeconds: number;
  hidden?: boolean;
}

/**
 * Static 2D SVG poster of the 90-second speech ribbon at uProgress = 0.
 * Ships in SSR HTML so crawlers, slow devices, reduced-motion users, and
 * WebGL context-loss fallbacks see a complete technical diagram with zero CLS.
 */
export function RibbonPoster({
  wordCount,
  durationSeconds,
  hidden = false,
}: RibbonPosterProps) {
  return (
    <div
      className={hidden ? 'sr-only' : 'w-full'}
      data-ribbon-poster="true"
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/ribbon-poster.svg"
        width={1200}
        height={480}
        alt={`A ${Math.round(durationSeconds)}-second consultation drawn as one ribbon of ${wordCount} words resolving into four note sections`}
        className="w-full h-auto block"
      />
    </div>
  );
}
