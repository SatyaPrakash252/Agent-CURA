'use client';

import React, { useEffect } from 'react';
import { CheckIcon } from '../icons/CheckIcon.svg';
import { CloseIcon } from '../icons/CloseIcon.svg';
import { WarningIcon } from '../icons/WarningIcon.svg';

export type ToastType = 'success' | 'error' | 'warning' | 'info';

export interface ToastProps {
  id: string;
  type: ToastType;
  message: string;
  duration?: number;
  onDismiss: (id: string) => void;
}

export function Toast({
  id,
  type,
  message,
  duration = 5000,
  onDismiss,
}: ToastProps) {
  useEffect(() => {
    if (duration <= 0) return;
    const timer = setTimeout(() => onDismiss(id), duration);
    return () => clearTimeout(timer);
  }, [id, duration, onDismiss]);

  const needsReview = type === 'error' || type === 'warning';
  const liveRole = type === 'error' ? 'alert' : 'status';

  return (
    <div
      role={liveRole}
      className={`flex items-start gap-3 rounded-none bg-surface border border-ink shadow-dialog px-4 py-3 max-w-[360px] ${
        needsReview ? 'border-l-2 border-l-accent' : ''
      }`}
    >
      <span className={`pt-1 ${needsReview ? 'text-accent' : 'text-ink'}`}>
        {needsReview ? (
          <WarningIcon size={16} />
        ) : type === 'success' ? (
          <CheckIcon size={16} />
        ) : null}
      </span>

      <div className="flex-1 min-w-0">
        {needsReview ? (
          <p className="font-mono text-micro text-accent">
            {type === 'error' ? 'Error — requires review' : 'Requires review'}
          </p>
        ) : null}
        <p className="font-sans text-meta text-ink">{message}</p>
      </div>

      <button
        type="button"
        onClick={() => onDismiss(id)}
        aria-label="Dismiss notification"
        className="inline-flex min-h-[28px] min-w-[28px] items-center justify-center text-ink-70 hover:text-ink transition-colors duration-state ease-ui"
      >
        <CloseIcon size={16} />
      </button>
    </div>
  );
}

interface ToastContainerProps {
  toasts: Array<{ id: string; type: ToastType; message: string }>;
  onDismiss: (id: string) => void;
}

export function ToastContainer({ toasts, onDismiss }: ToastContainerProps) {
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-[calc(100vw-32px)]"
    >
      {toasts.map((t) => (
        <Toast
          key={t.id}
          id={t.id}
          type={t.type}
          message={t.message}
          onDismiss={onDismiss}
        />
      ))}
    </div>
  );
}

export default Toast;
