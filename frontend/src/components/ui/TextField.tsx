'use client';

import React, { forwardRef } from 'react';
import { useFieldContext } from './Field';

export interface TextFieldBaseProps {
  invalid?: boolean;
  mono?: boolean;
  className?: string;
}

export type TextFieldProps = TextFieldBaseProps &
  (
    | ({ multiline?: false } & React.InputHTMLAttributes<HTMLInputElement>)
    | ({ multiline: true } & React.TextareaHTMLAttributes<HTMLTextAreaElement>)
  );

export const TextField = forwardRef<
  HTMLInputElement | HTMLTextAreaElement,
  TextFieldProps
>(function TextField(props, ref) {
  const ctx = useFieldContext();
  const {
    multiline,
    invalid,
    mono = false,
    className = '',
    id,
    required,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    ...rest
  } = props;

  const isInvalid = Boolean(invalid ?? ctx?.invalid);
  const resolvedId = id ?? ctx?.id;
  const resolvedDescribedBy =
    [ctx?.describedBy, ariaDescribedBy].filter(Boolean).join(' ') || undefined;
  const resolvedRequired = required ?? ctx?.required;

  const sharedClasses = [
    'w-full min-h-[44px] rounded-control bg-surface px-3 py-2 text-body text-ink',
    'border transition-colors duration-state ease-ui',
    'placeholder:text-ink-55 disabled:opacity-50 disabled:cursor-not-allowed',
    mono ? 'font-mono text-meta' : 'font-sans',
    isInvalid ? 'border-accent' : 'border-rule focus:border-ink',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  if (multiline) {
    return (
      <textarea
        ref={ref as React.Ref<HTMLTextAreaElement>}
        id={resolvedId}
        required={resolvedRequired}
        aria-describedby={resolvedDescribedBy}
        aria-invalid={ariaInvalid ?? (isInvalid ? true : undefined)}
        className={sharedClasses}
        {...(rest as React.TextareaHTMLAttributes<HTMLTextAreaElement>)}
      />
    );
  }

  return (
    <input
      ref={ref as React.Ref<HTMLInputElement>}
      id={resolvedId}
      required={resolvedRequired}
      aria-describedby={resolvedDescribedBy}
      aria-invalid={ariaInvalid ?? (isInvalid ? true : undefined)}
      className={sharedClasses}
      {...(rest as React.InputHTMLAttributes<HTMLInputElement>)}
    />
  );
});

export default TextField;
