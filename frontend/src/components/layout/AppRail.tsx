'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import Button from '@/components/ui/Button';
import Dialog from '@/components/ui/Dialog';
import StatusChip from '@/components/ui/StatusChip';
import Wordmark from '@/components/ui/Wordmark';
import { CloseIcon } from '@/components/icons';
import { useAuth } from '@/hooks/useAuth';
import { API_V1 } from '@/lib/constants';
import type { HealthResponse } from '@/types';

interface NavRoute {
  href: string;
  label: string;
  adminOnly?: boolean;
}

const ROUTES: NavRoute[] = [
  { href: '/dashboard', label: 'Dashboard' },
  { href: '/consultation', label: 'Consultation' },
  { href: '/patients', label: 'Patients' },
  { href: '/history', label: 'History' },
  { href: '/database', label: 'Database', adminOnly: true },
];

export function AppRail() {
  const pathname = usePathname();
  const { user, logout } = useAuth();

  const [menuOpen, setMenuOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [apiState, setApiState] = useState<'checking' | 'waking' | 'ready' | 'offline'>('checking');
  const [attempt, setAttempt] = useState(1);

  useEffect(() => {
    let active = true;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let pollTimer: ReturnType<typeof setInterval> | null = null;

    const probe = async (tryCount: number) => {
      if (!active) return;
      const slowHintTimer = setTimeout(() => {
        if (active && apiState !== 'ready') setApiState('waking');
      }, 1200);

      const controller = new AbortController();
      const abortTimer = setTimeout(() => controller.abort(), 12000);
      try {
        const res = await fetch(`${API_V1}/health`, {
          signal: controller.signal,
          cache: 'no-store',
        });
        clearTimeout(slowHintTimer);
        clearTimeout(abortTimer);
        if (!active) return;

        if (res.ok) {
          const data = (await res.json()) as HealthResponse;
          setHealth(data);
          setApiState('ready');
          setAttempt(tryCount);
          return;
        }
      } catch {
        clearTimeout(slowHintTimer);
        clearTimeout(abortTimer);
      }

      if (!active) return;
      setAttempt(tryCount);
      if (tryCount < 3) {
        setApiState('waking');
        retryTimer = setTimeout(() => void probe(tryCount + 1), tryCount * 3000);
      } else {
        setApiState('offline');
      }
    };

    void probe(1);
    pollTimer = setInterval(() => void probe(1), 60000);

    return () => {
      active = false;
      if (retryTimer) clearTimeout(retryTimer);
      if (pollTimer) clearInterval(pollTimer);
    };
    // Run single lifecycle probe loop
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const visibleRoutes = ROUTES.filter(
    (route) => !route.adminOnly || user?.role === 'admin'
  );

  const apiLabel =
    apiState === 'ready'
      ? `API ready${health?.version ? ` · v${health.version}` : ''}`
      : apiState === 'waking'
      ? `Waking the API · usually 40s · attempt ${attempt}`
      : apiState === 'checking'
      ? 'Checking API'
      : 'API unreachable';

  const identityText = user?.full_name || user?.username || 'Clinician';

  return (
    <header className="sticky top-0 z-30 border-b border-ink bg-paper">
      <div className="max-w-container mx-auto px-page h-rail flex items-center justify-between gap-4">
        <div className="flex items-center gap-6 min-w-0">
          <Link
            href="/"
            aria-label="CURA home"
            className="inline-flex min-h-[44px] items-center shrink-0"
          >
            <Wordmark className="text-h3" />
          </Link>

          <nav aria-label="Workspace navigation" className="hidden lg:flex items-center gap-6">
            {visibleRoutes.map((route) => {
              const active = pathname === route.href;
              return (
                <Link
                  key={route.href}
                  href={route.href}
                  aria-current={active ? 'page' : undefined}
                  className={`inline-flex min-h-[44px] items-center border-b-2 font-sans text-meta transition-colors duration-state ease-ui ${
                    active
                      ? 'border-ink text-ink font-medium'
                      : 'border-transparent text-ink-70 hover:text-ink'
                  }`}
                >
                  {route.label}
                </Link>
              );
            })}
          </nav>
        </div>

        {/* Fixed controls strip: readiness, help affordance (WCAG 3.2.6), identity, sign out */}
        <div className="flex items-center gap-3 shrink-0">
          <span className="hidden xl:inline-block font-mono text-micro text-ink-70 tabular-nums">
            {apiLabel}
          </span>

          <Button
            variant="ghost"
            size="sm"
            aria-haspopup="dialog"
            aria-expanded={helpOpen}
            onClick={() => setHelpOpen(true)}
          >
            Help
          </Button>

          <div className="hidden md:flex items-center gap-2 border-l border-rule pl-3 min-w-0">
            <span
              className="font-mono text-meta text-ink truncate max-w-[180px]"
              title={`${identityText} (${user?.role || 'clinician'})`}
            >
              {identityText}
            </span>
            <Button variant="secondary" size="sm" onClick={() => void logout()}>
              Sign out
            </Button>
          </div>

          <button
            type="button"
            onClick={() => setMenuOpen((prev) => !prev)}
            aria-expanded={menuOpen}
            aria-controls="mobile-workspace-nav"
            aria-label={menuOpen ? 'Close workspace menu' : 'Open workspace menu'}
            className="lg:hidden inline-flex min-h-[44px] min-w-[44px] items-center justify-center border border-ink bg-surface px-2 font-mono text-meta text-ink"
          >
            {menuOpen ? <CloseIcon size={18} /> : 'Menu'}
          </button>
        </div>
      </div>

      {/* Mobile workspace drawer directly under the rail */}
      {menuOpen && (
        <div
          id="mobile-workspace-nav"
          className="lg:hidden border-t border-ink bg-surface px-page py-4 space-y-4"
        >
          <nav aria-label="Mobile workspace navigation" className="flex flex-col border-t border-rule">
            {visibleRoutes.map((route) => {
              const active = pathname === route.href;
              return (
                <Link
                  key={route.href}
                  href={route.href}
                  onClick={() => setMenuOpen(false)}
                  aria-current={active ? 'page' : undefined}
                  className={`flex min-h-[44px] items-center justify-between border-b border-rule px-2 font-sans text-body ${
                    active ? 'text-ink font-medium bg-paper' : 'text-ink-70'
                  }`}
                >
                  <span>{route.label}</span>
                  {active ? <StatusChip variant="ok" label="Active" /> : null}
                </Link>
              );
            })}
          </nav>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
            <div className="space-y-1">
              <p className="font-mono text-meta text-ink">{identityText}</p>
              <p className="font-mono text-micro text-ink-55">{apiLabel}</p>
            </div>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setMenuOpen(false);
                void logout();
              }}
            >
              Sign out
            </Button>
          </div>
        </div>
      )}

      <Dialog
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
        title="Workspace reference and limits"
        description="Operational guarantees, free-tier API behaviour, and clinical boundaries."
        size="md"
        footer={
          <Button variant="primary" onClick={() => setHelpOpen(false)}>
            Close
          </Button>
        }
      >
        <div className="space-y-4 font-sans text-body text-ink-70">
          <div className="border-t border-b border-rule py-3 space-y-1 font-mono text-meta text-ink">
            <p>Backend status: {apiLabel}</p>
            <p>
              STT: Deepgram ({health?.deepgram_configured ? 'configured' : 'unavailable'}) · Whisper ({health?.whisper_loaded ? 'loaded' : 'standby'})
            </p>
            <p>
              LLM & Database: Groq ({health?.groq_configured ? 'configured' : 'unavailable'}) · PostgreSQL ({health?.supabase_connected ? 'connected' : 'unavailable'})
            </p>
          </div>

          <div className="space-y-2">
            <h3 className="text-h3 text-ink">Free-tier cold starts</h3>
            <p>
              The backend runs on a free Render instance that spins down after 15 minutes idle. Initial requests after idle typically take 30 to 60 seconds while the container wakes.
            </p>
          </div>

          <div className="space-y-2">
            <h3 className="text-h3 text-ink">Clinical verification and quotas</h3>
            <p>
              Organization quotas are capped at 90 LLM agent calls per day and 60 Deepgram audio minutes per day. Model-generated SOAP notes, ICD-10 candidates, and safety flags require clinician verification before clinical reliance.
            </p>
          </div>

          <div className="space-y-2">
            <h3 className="text-h3 text-ink">Keyboard navigation</h3>
            <p>
              Use Tab to move through workspace routes, table action controls, and dialogs; press Escape to close modals. Database Explorer is restricted to administrator accounts in non-production environments.
            </p>
          </div>
        </div>
      </Dialog>
    </header>
  );
}

export default AppRail;
