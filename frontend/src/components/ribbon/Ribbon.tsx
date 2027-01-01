'use client';

import React, { useEffect, useRef, useState } from 'react';
import { RibbonPoster } from '@/components/ribbon/RibbonPoster';
import type { RibbonSceneHandle, RibbonWordSample } from '@/components/ribbon/scene';

export interface RibbonProps {
  wordCount: number;
  durationSeconds: number;
  icdCodes: Array<{ code: string; description: string }>;
}

interface NavigatorCapabilities extends Navigator {
  deviceMemory?: number;
  connection?: { saveData?: boolean };
}

interface RibbonJsonPayload {
  meta?: { duration_seconds?: number };
  words?: RibbonWordSample[];
}

const LANE_DOM_POSITIONS = [
  { key: 'S', label: 'Subjective', topPct: '23%' },
  { key: 'O', label: 'Objective', topPct: '41%' },
  { key: 'A', label: 'Assessment', topPct: '59%' },
  { key: 'P', label: 'Plan', topPct: '77%' },
] as const;

function shouldAllowWebGLRibbon(): boolean {
  if (typeof window === 'undefined') return false;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return false;
  if (window.innerWidth < 768) return false;

  const nav = navigator as NavigatorCapabilities;
  if (nav.connection?.saveData) return false;
  if (typeof nav.deviceMemory === 'number' && nav.deviceMemory <= 4) return false;
  if (
    typeof navigator.hardwareConcurrency === 'number' &&
    navigator.hardwareConcurrency <= 4 &&
    window.matchMedia('(pointer: coarse)').matches
  ) {
    return false;
  }

  return true;
}

function hasWebGL2Context(): boolean {
  try {
    const probe = document.createElement('canvas');
    return Boolean(probe.getContext('webgl2'));
  } catch {
    return false;
  }
}

export function Ribbon({ wordCount, durationSeconds, icdCodes }: RibbonProps) {
  const bandRef = useRef<HTMLDivElement | null>(null);
  const canvasHostRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<RibbonSceneHandle | null>(null);
  const warnedContextLostRef = useRef(false);
  const progressRef = useRef(0);

  const [canvasActive, setCanvasActive] = useState(false);
  const [structuredLocked, setStructuredLocked] = useState(false);
  const [progress, setProgress] = useState(0);
  const [reducedMotion, setReducedMotion] = useState(false);

  // Track prefers-reduced-motion dynamically and tear down 3D immediately if enabled
  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const sync = () => {
      setReducedMotion(mq.matches);
      if (mq.matches && sceneRef.current) {
        sceneRef.current.dispose();
        sceneRef.current = null;
        setCanvasActive(false);
      }
    };
    sync();
    mq.addEventListener('change', sync);
    return () => mq.removeEventListener('change', sync);
  }, []);

  // Lazy-load Three.js only after LCP, on idle, and within 400px of viewport
  useEffect(() => {
    if (reducedMotion || !shouldAllowWebGLRibbon()) return;
    const band = bandRef.current;
    const host = canvasHostRef.current;
    if (!band || !host) return;

    let cancelled = false;
    let idleId: number | null = null;
    let fallbackTimer: number | null = null;
    let visibilityObserver: IntersectionObserver | null = null;

    const mountAfterIdle = () => {
      if (cancelled) return;
      const runInit = async () => {
        if (cancelled || sceneRef.current || !shouldAllowWebGLRibbon() || !hasWebGL2Context()) {
          return;
        }
        try {
          const [{ mountRibbonScene }, res] = await Promise.all([
            import('@/components/ribbon/scene'),
            fetch('/data/ribbon.json'),
          ]);
          if (cancelled || !res.ok) return;
          const payload = (await res.json()) as RibbonJsonPayload;
          if (cancelled || !payload.words?.length) return;

          const handle = mountRibbonScene(
            host,
            payload.words,
            payload.meta?.duration_seconds ?? durationSeconds,
            {
              onReady: () => {
                if (!cancelled) setCanvasActive(true);
              },
              onProgressRender: (p) => {
                if (!cancelled) setProgress(p);
              },
              onContextLost: (canRetry) => {
                if (!warnedContextLostRef.current) {
                  warnedContextLostRef.current = true;
                  // Single warning without retrying infinitely on context loss
                  console.warn('Ribbon WebGL context lost; showing static SVG poster.');
                }
                if (!cancelled) setCanvasActive(false);
                if (!canRetry && sceneRef.current) {
                  sceneRef.current.dispose();
                  sceneRef.current = null;
                }
              },
            }
          );

          if (cancelled) {
            handle.dispose();
            return;
          }
          sceneRef.current = handle;
          handle.setProgress(progressRef.current, false);

          visibilityObserver = new IntersectionObserver(
            (entries) => {
              const visible = Boolean(entries[0]?.isIntersecting);
              handle.setVisible(visible);
            },
            { threshold: 0.01 }
          );
          visibilityObserver.observe(band);
        } catch {
          if (!cancelled) setCanvasActive(false);
        }
      };

      const schedule = () => {
        if (cancelled) return;
        const win = window as Window & {
          requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
          cancelIdleCallback?: (id: number) => void;
        };
        if (typeof win.requestIdleCallback === 'function') {
          idleId = win.requestIdleCallback(() => void runInit(), { timeout: 1500 });
        } else {
          fallbackTimer = window.setTimeout(() => void runInit(), 120);
        }
      };

      if (document.readyState === 'complete') {
        schedule();
      } else {
        window.addEventListener('load', schedule, { once: true });
      }
    };

    const proximityObserver = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          proximityObserver.disconnect();
          mountAfterIdle();
        }
      },
      { rootMargin: '400px 0px' }
    );
    proximityObserver.observe(band);

    return () => {
      cancelled = true;
      proximityObserver.disconnect();
      visibilityObserver?.disconnect();
      const win = window as Window & { cancelIdleCallback?: (id: number) => void };
      if (idleId !== null && typeof win.cancelIdleCallback === 'function') {
        win.cancelIdleCallback(idleId);
      }
      if (fallbackTimer !== null) window.clearTimeout(fallbackTimer);
      if (sceneRef.current) {
        sceneRef.current.dispose();
        sceneRef.current = null;
      }
      setCanvasActive(false);
    };
  }, [durationSeconds, reducedMotion]);

  // Sync scroll position -> uProgress when not locked by keyboard toggle and not reduced motion
  useEffect(() => {
    if (reducedMotion || structuredLocked) return;

    let rafId: number | null = null;
    const updateFromScroll = () => {
      rafId = null;
      const band = bandRef.current;
      if (!band) return;
      const rect = band.getBoundingClientRect();
      const vh = Math.max(window.innerHeight, 1);
      const raw = (vh * 0.52 - rect.top) / Math.max(rect.height * 0.42, 1);
      const next = Math.min(1, Math.max(0, raw));
      progressRef.current = next;
      setProgress(next);
      sceneRef.current?.setProgress(next, true);
    };

    const onScroll = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(updateFromScroll);
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    updateFromScroll();
    return () => {
      window.removeEventListener('scroll', onScroll);
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, [reducedMotion, structuredLocked]);

  const handleToggleStructured = () => {
    const nextLocked = !structuredLocked;
    setStructuredLocked(nextLocked);
    const target = nextLocked ? 1 : 0;
    progressRef.current = target;
    setProgress(target);
    sceneRef.current?.setProgress(target, false);
  };

  const resolvedState = progress >= 0.65;
  const shownCodes = icdCodes.slice(0, 3);

  return (
    <div ref={bandRef} className="w-full space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-rule pb-3">
        <div className="flex flex-wrap items-center gap-4">
          <span
            className="font-mono text-meta text-ink-70 tabular-nums"
            data-testid="ribbon-progress"
          >
            uProgress {progress.toFixed(2)}
          </span>
          <span className="font-mono text-meta text-ink-55 tabular-nums">
            {canvasActive ? 'WebGL2 · orthographic ribbon' : 'Static poster'}
          </span>
        </div>

        <button
          type="button"
          onClick={handleToggleStructured}
          aria-pressed={structuredLocked}
          data-testid="ribbon-structured-toggle"
          className="inline-flex min-h-[44px] items-center border border-ink bg-paper px-3 py-1 font-mono text-meta text-ink hover:bg-ink hover:text-paper transition-colors duration-state ease-ui"
        >
          {structuredLocked ? 'Speech view' : 'Structured view'}
        </button>
      </div>

      {/* Stage box preserves exact 1200:480 ratio across poster and WebGL canvas for zero CLS */}
      <div className="relative w-full aspect-[5/2] border border-rule bg-paper overflow-hidden">
        <RibbonPoster
          wordCount={wordCount}
          durationSeconds={durationSeconds}
          hidden={canvasActive}
        />

        <div
          ref={canvasHostRef}
          className={
            canvasActive
              ? 'absolute inset-0 w-full h-full visible pointer-events-auto'
              : 'absolute inset-0 w-full h-full invisible pointer-events-none'
          }
          data-testid="ribbon-canvas-host"
        />

        {/* Accessible DOM labels rendered outside the canvas when WebGL takes over */}
        {canvasActive ? (
          <div className="pointer-events-none absolute inset-0" aria-label="SOAP lane markers">
            {LANE_DOM_POSITIONS.map((lane) => (
              <span
                key={lane.key}
                style={{ top: lane.topPct }}
                className={`absolute left-3 -translate-y-1/2 border px-2 py-1 font-mono text-micro transition-colors duration-move ease-ui bg-paper ${
                  resolvedState ? 'border-ink text-ink' : 'border-rule text-ink-55'
                }`}
              >
                {lane.key} · {lane.label}
              </span>
            ))}

            {shownCodes.map((item, idx) => (
              <span
                key={item.code}
                style={{ top: LANE_DOM_POSITIONS[Math.min(3, idx + 1)].topPct }}
                className={`hidden md:inline-block absolute right-3 -translate-y-1/2 border px-2 py-1 font-mono text-micro tabular-nums transition-colors duration-move ease-ui bg-paper ${
                  resolvedState ? 'border-ink text-ink' : 'border-rule text-ink-55'
                }`}
              >
                {item.code}
              </span>
            ))}
          </div>
        ) : null}
      </div>

      <p className="font-mono text-meta text-ink-55">
        {canvasActive
          ? 'Drag to tilt ±12° on desktop pointers. Scroll or activate Structured view to resolve the ribbon into four clinical lanes.'
          : `Static consultation diagram (${wordCount} spoken words mapped to the four clinical sections below).`}
      </p>
    </div>
  );
}
