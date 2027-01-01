import React from 'react';
import type { IconProps } from './MicIcon.svg';

export function SwapIcon({ className = '', size = 20, title }: IconProps) {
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
      <path d="M3 7H16" />
      <path d="M12.5 3.5L16 7L12.5 10.5" />
      <path d="M17 13H4" />
      <path d="M7.5 9.5L4 13L7.5 16.5" />
    </svg>
  );
}
