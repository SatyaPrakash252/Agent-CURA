'use client';

import React, { useEffect, useState } from 'react';
import Button from '@/components/ui/Button';
import CopyButton from '@/components/ui/CopyButton';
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
import TextField from '@/components/ui/TextField';
import { WarningIcon } from '@/components/icons';
import { authFetch } from '@/lib/authClient';
import { API_V1 } from '@/lib/constants';
import type { PatientResponse } from '@/types';

interface HistoryRecord {
  session_id: string;
  patient_id: string;
  soap_subjective: string;
  soap_objective: string;
  soap_assessment: string;
  soap_plan: string;
  confidence_score: number;
  billing_codes: Array<{ code: string; description?: string }>;
  safety_flags: Array<{ level: string; message: string }>;
  created_at: string;
}

export default function HistoryPage() {
  const [records, setRecords] = useState<HistoryRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [allPatients, setAllPatients] = useState<PatientResponse[]>([]);

  useEffect(() => {
    if (typeof window !== 'undefined') {
      const initial = new URLSearchParams(window.location.search).get('patient');
      if (initial) setSearch(initial);
    }

    const fetchPatients = async () => {
      try {
        const res = await authFetch(`${API_V1}/patients/?limit=100`);
        if (res.ok) setAllPatients((await res.json()) as PatientResponse[]);
      } catch {
        // Non-blocking quick filter list
      }
    };
    void fetchPatients();
  }, []);

  const fetchHistory = async (patientId: string) => {
    if (!patientId.trim()) {
      setRecords([]);
      return;
    }
    setLoading(true);
    try {
      const res = await authFetch(
        `${API_V1}/patients/${encodeURIComponent(patientId)}/history`
      );
      if (res.ok) {
        const data = await res.json();
        setRecords(Array.isArray(data) ? (data as HistoryRecord[]) : []);
      } else {
        setRecords([]);
      }
    } catch {
      setRecords([]);
    } finally {
      setLoading(false);
    }
  };

  const fetchRecentConsultations = async () => {
    setLoading(true);
    try {
      const res = await authFetch(`${API_V1}/consultation/`);
      if (res.ok) {
        const data = await res.json();
        setRecords(Array.isArray(data) ? (data as HistoryRecord[]) : []);
      } else {
        setRecords([]);
      }
    } catch {
      setRecords([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!search.trim()) {
      void fetchRecentConsultations();
      return;
    }
    const timer = setTimeout(() => void fetchHistory(search.trim()), 400);
    return () => clearTimeout(timer);
  }, [search]);

  return (
    <div className="space-y-6">
      <div className="border-b border-ink pb-4 space-y-2">
        <h1 className="text-h1 text-ink">Consultation history</h1>
        <p className="font-serif text-body text-ink-70">
          Inspect finalized clinical notes, billing codes, and safety flags across consultations or filter by Patient ID.
        </p>
      </div>

      {/* Filter input */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
        <div className="flex-1">
          <label htmlFor="history-patient-filter" className="sr-only">
            Filter consultations by Patient ID
          </label>
          <TextField
            id="history-patient-filter"
            type="search"
            mono
            placeholder="Filter by Patient ID (e.g. PAT-2041)…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        {search ? (
          <Button variant="secondary" onClick={() => setSearch('')}>
            Clear filter
          </Button>
        ) : null}
      </div>

      {/* Recent patients quick filters */}
      {allPatients.length > 0 && !search ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-micro text-ink-55 mr-2">Recent patients:</span>
          {allPatients.slice(0, 8).map((p) => (
            <button
              key={p.patient_id}
              type="button"
              onClick={() => setSearch(p.patient_id)}
              className="min-h-[36px] border border-rule bg-surface px-3 py-1 font-mono text-micro text-ink-70 hover:border-ink hover:text-ink transition-colors duration-state ease-ui"
            >
              {p.patient_id}
              {p.name ? ` · ${p.name}` : ''}
            </button>
          ))}
        </div>
      ) : null}

      {/* Consultation table */}
      <Table regionLabel="Consultation records">
        <TableCaption srOnly>
          Consultation log with expandable SOAP notes, billing codes, and safety flags
        </TableCaption>
        <TableHead>
          <TableRow>
            <TableHeaderCell>Timestamp</TableHeaderCell>
            <TableHeaderCell>Patient ID</TableHeaderCell>
            <TableHeaderCell>Assessment</TableHeaderCell>
            <TableHeaderCell numeric>Codes</TableHeaderCell>
            <TableHeaderCell numeric>Score</TableHeaderCell>
            <TableHeaderCell className="text-right">Record</TableHeaderCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {loading ? (
            <TableRow>
              <TableCell colSpan={6} className="py-8 text-center font-mono text-meta text-ink-55">
                Loading consultation history…
              </TableCell>
            </TableRow>
          ) : records.length === 0 ? (
            <TableRow>
              <TableCell colSpan={6} className="py-8 text-center font-sans text-body text-ink-70">
                {search.trim()
                  ? `No consultations found for "${search.trim()}".`
                  : 'No consultations recorded yet.'}
              </TableCell>
            </TableRow>
          ) : (
            records.map((r, idx) => {
              const exp = expandedId === r.session_id;
              const score = r.confidence_score ?? 0;
              return (
                <React.Fragment key={r.session_id || idx}>
                  <TableRow>
                    <TableCell mono className="whitespace-nowrap">
                      {r.created_at?.slice(0, 16)?.replace('T', ' ') || '—'}
                    </TableCell>
                    <TableCell mono className="whitespace-nowrap font-medium">
                      {r.patient_id}
                    </TableCell>
                    <TableCell className="max-w-[360px]">
                      <span className="line-clamp-2 text-body text-ink-70">
                        {r.soap_assessment || 'No assessment recorded'}
                      </span>
                    </TableCell>
                    <TableCell numeric>{String(r.billing_codes?.length || 0)}</TableCell>
                    <TableCell numeric>
                      <StatusChip
                        variant={score >= 80 ? 'ok' : 'review'}
                        label={score >= 80 ? `${score}%` : `${score}% · Requires review`}
                      />
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        variant="secondary"
                        size="sm"
                        aria-expanded={exp}
                        onClick={() => setExpandedId(exp ? null : r.session_id)}
                      >
                        {exp ? 'Hide' : 'Inspect'}
                      </Button>
                    </TableCell>
                  </TableRow>

                  {exp && (
                    <TableRow>
                      <TableCell colSpan={6} className="bg-paper p-6">
                        <div className="space-y-4">
                          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
                            <span className="font-mono text-meta text-ink-70">
                              Session {r.session_id}
                            </span>
                            <CopyButton value={r.session_id} label="Copy session ID" />
                          </div>

                          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            {[
                              { key: 'Subjective', val: r.soap_subjective },
                              { key: 'Objective', val: r.soap_objective },
                              { key: 'Assessment', val: r.soap_assessment },
                              { key: 'Plan', val: r.soap_plan },
                            ].map((sec) => (
                              <div key={sec.key} className="border border-rule bg-surface p-4 space-y-1">
                                <h3 className="font-mono text-meta font-medium text-ink">
                                  {sec.key}
                                </h3>
                                <p className="font-sans text-body text-ink-70 whitespace-pre-line">
                                  {sec.val || '—'}
                                </p>
                              </div>
                            ))}
                          </div>

                          {r.billing_codes && r.billing_codes.length > 0 ? (
                            <div className="space-y-2">
                              <h3 className="font-mono text-meta font-medium text-ink">
                                Billing codes
                              </h3>
                              <div className="flex flex-wrap gap-2">
                                {r.billing_codes.map((b, j) => (
                                  <span
                                    key={j}
                                    className="border border-rule bg-surface px-3 py-1 font-mono text-micro text-ink"
                                  >
                                    {b.code}
                                    {b.description ? ` · ${b.description}` : ''}
                                  </span>
                                ))}
                              </div>
                            </div>
                          ) : null}

                          {r.safety_flags && r.safety_flags.length > 0 ? (
                            <div className="border border-accent bg-surface p-4 space-y-2">
                              <h3 className="flex items-center gap-2 font-mono text-meta font-medium text-accent">
                                <WarningIcon size={16} />
                                <span>Requires review · Safety flags</span>
                              </h3>
                              <ul className="space-y-1">
                                {r.safety_flags.map((f, j) => (
                                  <li key={j} className="font-sans text-meta text-accent">
                                    [{f.level}] {f.message}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          ) : null}
                        </div>
                      </TableCell>
                    </TableRow>
                  )}
                </React.Fragment>
              );
            })
          )}
        </TableBody>
      </Table>
    </div>
  );
}
