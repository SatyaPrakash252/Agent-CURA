import React from 'react';
import type { IconProps } from './MicIcon.svg';

export function WarningIcon({ className = '', size = 20, title }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="square"
      strokeLinejoin="miter"
      className={`shrink-0 ${className}`.trim()}
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
    >
      {title ? <title>{title}</title> : null}
      <path d="M10 3L18 17H2L10 3Z" />
      <path d="M10 8.5V12.5" />
      <path d="M10 14.75V15" />
    </svg>
  );
}
