import React from 'react';

export interface WordmarkProps {
  className?: string;
}

/**
 * Typographic CURA wordmark set in Instrument Sans weight 500, -0.03em tracking.
 * Replaces the previous glowing shield SVG per Section 2.7 (#20).
 */
export function Wordmark({ className = '' }: WordmarkProps) {
  return (
    <span
      className={`inline-block font-sans font-medium tracking-[-0.03em] leading-none text-ink select-none ${className}`.trim()}
    >
      CURA
    </span>
  );
}

export default Wordmark;
