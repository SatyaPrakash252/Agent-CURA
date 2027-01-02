'use client';

import React, { useEffect, useRef, useState } from 'react';
import { CheckIcon } from '../icons/CheckIcon.svg';

export interface CopyButtonProps {
  value: string;
  label?: string;
  copiedLabel?: string;
  ariaLabel?: string;
  className?: string;
}

const COPIED_SWAP_MS = 400;

export function CopyButton({
  value,
  label = 'Copy',
  copiedLabel = 'Copied',
  ariaLabel,
  className = '',
}: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => {
        setCopied(false);
      }, COPIED_SWAP_MS);
    } catch {
      // Fallback if clipboard API rejects inside non-HTTPS context
      setCopied(false);
    }
  };

  const resolvedAriaLabel = ariaLabel
    ? copied
      ? `${copiedLabel}: ${ariaLabel}`
      : ariaLabel
    : undefined;

  return (
    <button
      type="button"
      onClick={handleCopy}
      aria-label={resolvedAriaLabel}
      className={`relative inline-flex min-h-[36px] min-w-[44px] items-center justify-center gap-1 rounded-none border border-rule bg-surface px-3 py-1 font-mono text-micro text-ink hover:border-ink transition-[transform,border-color] duration-state ease-ui active:translate-y-px ${className}`.trim()}
    >
      {copied ? (
        <>
          <CheckIcon size={14} />
          <span>{copiedLabel}</span>
        </>
      ) : (
        <span>{label}</span>
      )}
      <span className="sr-only" aria-live="polite">
        {copied ? `${copiedLabel} to clipboard` : ''}
      </span>
    </button>
  );
}

export default CopyButton;
