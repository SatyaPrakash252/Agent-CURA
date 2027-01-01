import React from 'react';
import { CheckIcon } from '../icons/CheckIcon.svg';
import { WarningIcon } from '../icons/WarningIcon.svg';

export type StatusVariant =
  | 'neutral'
  | 'ok'
  | 'review'
  | 'active'
  // Legacy compatibility variants mapped strictly onto Instrument semantics:
  | 'success'
  | 'info'
  | 'warning'
  | 'danger';

export interface StatusChipProps {
  label: string;
  variant?: StatusVariant;
  requiresReview?: boolean;
  livePulse?: boolean;
  className?: string;
}

type CanonicalKind = 'neutral' | 'ok' | 'review' | 'active';

function resolveVariant(variant: StatusVariant, requiresReview?: boolean): CanonicalKind {
  if (requiresReview || variant === 'review' || variant === 'warning' || variant === 'danger') {
    return 'review';
  }
  if (variant === 'ok' || variant === 'success') {
    return 'ok';
  }
  if (variant === 'active') {
    return 'active';
  }
  return 'neutral';
}

const STYLES: Record<CanonicalKind, string> = {
  neutral: 'bg-surface text-ink-70 border-rule',
  ok: 'bg-surface text-ink border-ink',
  active: 'bg-ink text-paper border-ink',
  review: 'bg-surface text-accent border-accent',
};

export function StatusChip({
  label,
  variant = 'neutral',
  requiresReview,
  livePulse = false,
  className = '',
}: StatusChipProps) {
  const kind = resolveVariant(variant, requiresReview);

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-control border px-2 py-1 font-mono text-micro leading-none whitespace-nowrap ${STYLES[kind]} ${className}`.trim()}
    >
      {kind === 'review' ? <WarningIcon size={14} /> : null}
      {kind === 'ok' ? <CheckIcon size={14} /> : null}
      {kind === 'active' ? (
        <span
          aria-hidden="true"
          className={`inline-block w-1.5 h-1.5 bg-paper ${livePulse ? 'cura-live-dot' : ''}`.trim()}
        />
      ) : null}
      <span>{label}</span>
    </span>
  );
}

export default StatusChip;
