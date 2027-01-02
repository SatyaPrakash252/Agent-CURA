'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import StatusChip from '@/components/ui/StatusChip';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import { ArrowIcon } from '@/components/icons';
import { useAuth } from '@/hooks/useAuth';
import { authFetch } from '@/lib/authClient';
import { API_V1 } from '@/lib/constants';

interface DashboardStats {
  patient_count: number;
  today_sessions: number;
  avg_confidence: number;
}

interface RecentConsultation {
  session_id: string;
  patient_id: string;
  soap_assessment: string;
  confidence_score: number;
  created_at: string;
}

function getGreeting(): string {
  const hrs = new Date().getHours();
  if (hrs < 12) return 'Good morning';
  if (hrs < 17) return 'Good afternoon';
  return 'Good evening';
}

function formatTime(dateStr: string): string {
  if (!dateStr) return '—';
  try {
    const d = new Date(dateStr);
    return d.toLocaleTimeString('en-IN', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
  } catch {
    return '—';
  }
}

export default function DashboardPage() {
  const router = useRouter();
  const { user } = useAuth();

  const [loading, setLoading] = useState(true);
  const [stats, setStats] = useState<DashboardStats>({
    patient_count: 0,
    today_sessions: 0,
    avg_confidence: 0,
  });
  const [recent, setRecent] = useState<RecentConsultation[]>([]);
  const [online, setOnline] = useState(false);
  const [wakeStatus, setWakeStatus] = useState('Checking API…');
  const [greeting, setGreeting] = useState('Good day');

  useEffect(() => {
    setGreeting(getGreeting());
  }, []);

  useEffect(() => {
    let cancelled = false;

    // Preserves exponential cold-start retry backoff (3s -> 6s -> 12s) for Render free tier
    const checkHealth = async (retries = 3, delay = 3000): Promise<boolean> => {
      for (let i = 0; i < retries; i++) {
        if (cancelled) return false;
        if (i > 0) {
          setWakeStatus(`Waking the API · usually 40s · attempt ${i + 1}`);
        }
        try {
          const res = await fetch(`${API_V1}/health`, {
            signal: AbortSignal.timeout(10000),
            cache: 'no-store',
          });
          if (res.ok) return true;
        } catch {
          // Retry after backoff window
        }
        if (i < retries - 1) {
          setWakeStatus(`Waking the API · usually 40s · attempt ${i + 1}`);
          await new Promise((r) => setTimeout(r, delay));
          delay *= 2;
        }
      }
      return false;
    };

    const load = async () => {
      try {
        const isOnline = await checkHealth();
        if (cancelled) return;
        setOnline(isOnline);
        setWakeStatus(isOnline ? 'API ready' : 'API unreachable after 3 attempts');

        if (isOnline) {
          const [statsRes, recentRes] = await Promise.allSettled([
            authFetch(`${API_V1}/consultation/stats/dashboard`),
            authFetch(`${API_V1}/consultation/`),
          ]);

          if (!cancelled && statsRes.status === 'fulfilled' && statsRes.value.ok) {
            setStats((await statsRes.value.json()) as DashboardStats);
          }

          if (!cancelled && recentRes.status === 'fulfilled' && recentRes.value.ok) {
            const list = await recentRes.value.json();
            if (Array.isArray(list)) setRecent(list.slice(0, 8));
          }
        }
      } catch {
        if (!cancelled) setWakeStatus('API unreachable');
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();

    const healthPoll = setInterval(async () => {
      try {
        const res = await fetch(`${API_V1}/health`, {
          signal: AbortSignal.timeout(8000),
          cache: 'no-store',
        });
        if (!cancelled) {
          setOnline(res.ok);
          setWakeStatus(res.ok ? 'API ready' : 'API unreachable');
        }
      } catch {
        if (!cancelled) {
          setOnline(false);
          setWakeStatus('API unreachable');
        }
      }
    }, 60000);

    return () => {
      cancelled = true;
      clearInterval(healthPoll);
    };
  }, []);

  const figures = [
    {
      label: 'Registered patients',
      value: loading ? '—' : String(stats.patient_count ?? 0),
      note: 'Organization scope',
    },
    {
      label: 'Sessions today',
      value: loading ? '—' : String(stats.today_sessions ?? 0),
      note: 'UTC calendar day',
    },
    {
      label: 'Mean auditor score',
      value: loading ? '—' : `${stats.avg_confidence ?? 0}%`,
      note: 'Self-reported model check',
    },
  ];

  return (
    <div className="space-y-8">
      {/* Header strip + primary workspace actions */}
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-6 border-b border-ink pb-6">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <StatusChip
              variant={online ? 'ok' : loading ? 'active' : 'review'}
              livePulse={loading}
              label={wakeStatus}
            />
            {user?.expertise ? (
              <span className="font-mono text-meta text-ink-70">
                {user.expertise} · {user.credentials || 'No credential ID'}
              </span>
            ) : null}
          </div>

          <h1 className="text-h1 text-ink">
            {greeting}, {user?.full_name || user?.username || 'Clinician'}
          </h1>
        </div>

        <div className="flex flex-wrap md:flex-nowrap items-center gap-3 shrink-0">
          <Link
            href="/consultation"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 whitespace-nowrap border border-ink bg-ink text-paper px-4 py-2 font-sans text-meta font-medium hover:bg-ink-70 hover:border-ink-70 transition-[transform,background-color,border-color] duration-state ease-ui active:translate-y-px"
          >
            <span>New consultation</span>
            <ArrowIcon size={16} />
          </Link>
          <Link
            href="/patients"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center border border-ink bg-surface text-ink px-4 py-2 font-sans text-meta font-medium hover:bg-paper transition-[transform,background-color] duration-state ease-ui active:translate-y-px"
          >
            Patients
          </Link>
          <Link
            href="/history"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center border border-ink bg-surface text-ink px-4 py-2 font-sans text-meta font-medium hover:bg-paper transition-[transform,background-color] duration-state ease-ui active:translate-y-px"
          >
            History
          </Link>
        </div>
      </div>

      {/* Three figures in mono separated by hairline rules */}
      <section aria-label="Workspace telemetry">
        <div className="grid grid-cols-1 md:grid-cols-3 border-t border-l border-ink bg-surface">
          {figures.map((fig) => (
            <div
              key={fig.label}
              className="border-r border-b border-ink p-6 flex flex-col justify-between gap-3"
            >
              <span className="font-sans text-meta text-ink-70">{fig.label}</span>
              <span className="font-mono text-h1 text-ink tabular-nums">
                {fig.value}
              </span>
              <span className="font-mono text-micro text-ink-55">{fig.note}</span>
            </div>
          ))}
        </div>
      </section>

      {/* Recent consultations table */}
      <section aria-labelledby="heading-recent" className="space-y-4">
        <div className="flex items-center justify-between gap-4">
          <h2 id="heading-recent" className="text-h2 text-ink">
            Recent consultations
          </h2>
          <Link
            href="/history"
            className="inline-flex min-h-[44px] items-center gap-1 font-sans text-meta text-ink underline underline-offset-4 hover:text-ink-70"
          >
            <span>All records</span>
            <ArrowIcon size={14} />
          </Link>
        </div>

        <Table regionLabel="Recent consultations">
          <TableCaption srOnly>
            Eight most recent finalized or queued consultations for this organization
          </TableCaption>
          <TableHead>
            <TableRow>
              <TableHeaderCell>Time</TableHeaderCell>
              <TableHeaderCell>Patient ID</TableHeaderCell>
              <TableHeaderCell>Assessment</TableHeaderCell>
              <TableHeaderCell numeric>Auditor score</TableHeaderCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {loading ? (
              <TableRow>
                <TableCell colSpan={4} className="py-8 text-center font-mono text-meta text-ink-55">
                  Loading consultation telemetry…
                </TableCell>
              </TableRow>
            ) : recent.length === 0 ? (
              <TableRow>
                <TableCell colSpan={4} className="py-8 text-center font-sans text-body text-ink-70">
                  {online
                    ? 'No consultations recorded for this organization yet.'
                    : 'Backend offline. Consultation rows load automatically once /api/v1/health responds.'}
                </TableCell>
              </TableRow>
            ) : (
              recent.map((row) => (
                <TableRow
                  key={row.session_id}
                  interactive
                  onClick={() =>
                    router.push(`/history?patient=${encodeURIComponent(row.patient_id)}`)
                  }
                >
                  <TableCell mono className="whitespace-nowrap">
                    {formatTime(row.created_at)}
                  </TableCell>
                  <TableCell mono className="whitespace-nowrap font-medium">
                    <Link
                      href={`/history?patient=${encodeURIComponent(row.patient_id)}`}
                      onClick={(e) => e.stopPropagation()}
                      className="underline-offset-4 hover:underline"
                    >
                      {row.patient_id}
                    </Link>
                  </TableCell>
                  <TableCell className="max-w-[440px]">
                    <span className="line-clamp-2 text-body text-ink-70">
                      {row.soap_assessment || 'No assessment text recorded'}
                    </span>
                  </TableCell>
                  <TableCell numeric>
                    <StatusChip
                      variant={(row.confidence_score || 0) >= 80 ? 'ok' : 'review'}
                      label={
                        (row.confidence_score || 0) >= 80
                          ? `${row.confidence_score}%`
                          : `${row.confidence_score || 0}% · Requires review`
                      }
                    />
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </section>
    </div>
  );
}
