import React from 'react';
import type { IconProps } from './MicIcon.svg';

export interface ArrowIconProps extends IconProps {
  direction?: 'right' | 'down' | 'left' | 'up';
}

const ROTATION: Record<NonNullable<ArrowIconProps['direction']>, string> = {
  right: 'rotate-0',
  down: 'rotate-90',
  left: 'rotate-180',
  up: '-rotate-90',
};

export function ArrowIcon({
  className = '',
  size = 20,
  direction = 'right',
  title,
}: ArrowIconProps) {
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
      className={`shrink-0 ${ROTATION[direction]} ${className}`.trim()}
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
    >
      {title ? <title>{title}</title> : null}
      <path d="M4 10H15.5" />
      <path d="M11 5.5L15.5 10L11 14.5" />
    </svg>
  );
}
