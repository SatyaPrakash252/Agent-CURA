'use client';

import React, { createContext, useContext, useId } from 'react';
import { WarningIcon } from '../icons/WarningIcon.svg';

interface FieldContextValue {
  id: string;
  describedBy?: string;
  invalid: boolean;
  required?: boolean;
}

const FieldContext = createContext<FieldContextValue | null>(null);

export function useFieldContext(): FieldContextValue | null {
  return useContext(FieldContext);
}

export interface FieldProps {
  label: string;
  htmlFor?: string;
  hint?: string;
  error?: string;
  required?: boolean;
  className?: string;
  children: React.ReactNode;
}

export function Field({
  label,
  htmlFor,
  hint,
  error,
  required,
  className = '',
  children,
}: FieldProps) {
  const autoId = useId();
  const fieldId = htmlFor || `field-${autoId}`;
  const hintId = hint ? `${fieldId}-hint` : undefined;
  const errorId = error ? `${fieldId}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined;

  return (
    <FieldContext.Provider
      value={{ id: fieldId, describedBy, invalid: Boolean(error), required }}
    >
      <div className={`space-y-1 ${className}`.trim()}>
        <label
          htmlFor={fieldId}
          className="block font-sans text-meta font-medium text-ink"
        >
          {label}
          {required ? (
            <span className="text-ink-55 font-mono text-micro ml-1">(required)</span>
          ) : null}
        </label>

        {children}

        {hint ? (
          <p id={hintId} className="font-sans text-meta text-ink-55">
            {hint}
          </p>
        ) : null}

        {error ? (
          <p
            id={errorId}
            role="alert"
            className="flex items-center gap-1 font-sans text-meta text-accent"
          >
            <WarningIcon size={16} />
            <span>{error}</span>
          </p>
        ) : null}
      </div>
    </FieldContext.Provider>
  );
}

export default Field;
