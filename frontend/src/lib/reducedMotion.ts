'use client';

import { useSyncExternalStore } from 'react';

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

// Evaluated once at module scope in the browser (Section 4.4 contract).
const mediaQuery: MediaQueryList | null =
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(REDUCED_MOTION_QUERY)
    : null;

const listeners = new Set<() => void>();
let subscribed = false;

function handleChange() {
  listeners.forEach((cb) => cb());
}

function ensureSubscribed() {
  if (!mediaQuery || subscribed) return;
  subscribed = true;
  if (typeof mediaQuery.addEventListener === 'function') {
    mediaQuery.addEventListener('change', handleChange);
  } else if (typeof mediaQuery.addListener === 'function') {
    mediaQuery.addListener(handleChange);
  }
}

export function getReducedMotionSnapshot(): boolean {
  return Boolean(mediaQuery?.matches);
}

function getServerSnapshot(): boolean {
  return false;
}

export function subscribeReducedMotion(listener: () => void): () => void {
  ensureSubscribed();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeReducedMotion,
    getReducedMotionSnapshot,
    getServerSnapshot
  );
}
