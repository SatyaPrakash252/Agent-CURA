import React from 'react';

export interface IconProps {
  className?: string;
  size?: number;
  title?: string;
}

export function MicIcon({ className = '', size = 20, title }: IconProps) {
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
      <rect x="7.5" y="2.5" width="5" height="8.5" rx="2.5" />
      <path d="M4.5 9.5V11C4.5 14.038 6.962 16.5 10 16.5C13.038 16.5 15.5 14.038 15.5 11V9.5" />
      <path d="M10 16.5V18.5" />
      <path d="M7 18.5H13" />
    </svg>
  );
}
