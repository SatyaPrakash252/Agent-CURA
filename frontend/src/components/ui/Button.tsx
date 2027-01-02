'use client';

import React, { forwardRef } from 'react';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'danger' | 'ghost';
  size?: 'sm' | 'md' | 'lg';
}

const SIZE_CLASSES: Record<NonNullable<ButtonProps['size']>, string> = {
  sm: 'min-h-[36px] min-w-[44px] px-3 py-1 text-meta',
  md: 'min-h-[44px] min-w-[44px] px-4 py-2 text-meta',
  lg: 'min-h-[44px] min-w-[44px] px-6 py-3 text-body',
};

const VARIANT_CLASSES: Record<NonNullable<ButtonProps['variant']>, string> = {
  primary:
    'bg-ink text-paper border border-ink hover:bg-ink-70 hover:border-ink-70 disabled:opacity-40',
  secondary:
    'bg-surface text-ink border border-ink hover:bg-paper disabled:opacity-40',
  danger:
    'bg-surface text-accent border border-accent hover:bg-accent hover:text-surface disabled:opacity-40',
  ghost:
    'bg-transparent text-ink border border-transparent hover:border-rule hover:bg-surface disabled:opacity-40',
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    children,
    variant = 'primary',
    size = 'md',
    type = 'button',
    className = '',
    ...rest
  },
  ref
) {
  return (
    <button
      ref={ref}
      type={type}
      className={`inline-flex items-center justify-center gap-2 rounded-none font-sans font-medium transition-[transform,background-color,border-color,color] duration-state ease-ui active:translate-y-px active:border-ink disabled:cursor-not-allowed disabled:active:translate-y-0 ${SIZE_CLASSES[size]} ${VARIANT_CLASSES[variant]} ${className}`.trim()}
      {...rest}
    >
      {children}
    </button>
  );
});

export default Button;
