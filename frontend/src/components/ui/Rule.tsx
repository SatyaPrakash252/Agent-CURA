import React from 'react';

export interface RuleProps {
  orientation?: 'horizontal' | 'vertical';
  emphasis?: 'subtle' | 'strong';
  decorative?: boolean;
  className?: string;
}

export function Rule({
  orientation = 'horizontal',
  emphasis = 'subtle',
  decorative = true,
  className = '',
}: RuleProps) {
  const color = emphasis === 'strong' ? 'bg-ink' : 'bg-rule';
  const shape = orientation === 'vertical' ? 'w-px self-stretch' : 'h-px w-full';

  return (
    <div
      role={decorative ? undefined : 'separator'}
      aria-orientation={decorative ? undefined : orientation}
      aria-hidden={decorative ? true : undefined}
      className={`${shape} ${color} shrink-0 ${className}`.trim()}
    />
  );
}

export default Rule;
