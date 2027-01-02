'use client';

import React, { useEffect, useState } from 'react';
import PatientList from '@/components/patients/PatientList';
import Button from '@/components/ui/Button';
import Dialog from '@/components/ui/Dialog';
import Field from '@/components/ui/Field';
import StatusChip from '@/components/ui/StatusChip';
import TextField from '@/components/ui/TextField';
import { WarningIcon } from '@/components/icons';
import { authFetch } from '@/lib/authClient';
import { API_V1 } from '@/lib/constants';
import type { ConsultationResult, PatientResponse } from '@/types';

interface HistoryEntry extends Partial<ConsultationResult> {
  soap_assessment?: string;
  soap_plan?: string;
}

export default function PatientsPage() {
  const [patients, setPatients] = useState<PatientResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [fetchError, setFetchError] = useState('');

  const [showModal, setShowModal] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [form, setForm] = useState({
    patient_id: '',
    name: '',
    age: '',
    gender: '',
    contact: '',
    notes: '',
  });

  const [selectedPatient, setSelectedPatient] = useState<PatientResponse | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  const fetchPatients = async (search = '') => {
    setLoading(true);
    setFetchError('');
    try {
      const res = await authFetch(
        `${API_V1}/patients/?search=${encodeURIComponent(search)}&limit=50`
      );
      if (res.ok) {
        setPatients((await res.json()) as PatientResponse[]);
      } else {
        setFetchError(`Failed to load patient directory (${res.status}).`);
      }
    } catch {
      setFetchError('Network error while loading patients.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void fetchPatients();
  }, []);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.patient_id.trim()) {
      setSubmitError('Patient ID is required.');
      return;
    }
    setSubmitting(true);
    setSubmitError('');
    try {
      const res = await authFetch(`${API_V1}/patients/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...form,
          patient_id: form.patient_id.trim(),
          age: form.age ? parseInt(form.age, 10) : null,
        }),
      });
      if (res.ok) {
        setShowModal(false);
        setForm({ patient_id: '', name: '', age: '', gender: '', contact: '', notes: '' });
        void fetchPatients();
      } else {
        const body = await res.json().catch(() => ({ detail: 'Failed to create patient.' }));
        setSubmitError(body.detail || `Error ${res.status}`);
      }
    } catch {
      setSubmitError('Network error while saving patient.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSelectPatient = async (patient: PatientResponse) => {
    setSelectedPatient(patient);
    setHistoryLoading(true);
    try {
      const res = await authFetch(
        `${API_V1}/patients/${encodeURIComponent(patient.patient_id)}/history`
      );
      if (res.ok) {
        const list = await res.json();
        setHistory(Array.isArray(list) ? list : []);
      } else {
        setHistory([]);
      }
    } catch {
      setHistory([]);
    } finally {
      setHistoryLoading(false);
    }
  };

  return (
    <div className="space-y-8">
      <div className="border-b border-ink pb-4 space-y-2">
        <h1 className="text-h1 text-ink">Patients</h1>
        <p className="font-serif text-body text-ink-70">
          Directory of synthetic or registered patients scoped to the authenticated organization. Select a row to inspect consultation history.
        </p>
      </div>

      {fetchError ? (
        <div
          role="alert"
          className="flex items-center gap-2 border border-accent bg-surface p-4 font-sans text-meta text-accent"
        >
          <WarningIcon size={16} />
          <span>{fetchError}</span>
        </div>
      ) : null}

      <PatientList
        patients={patients}
        isLoading={loading}
        onSearch={(q) => void fetchPatients(q)}
        onAddNew={() => {
          setSubmitError('');
          setShowModal(true);
        }}
        onSelectPatient={(p) => void handleSelectPatient(p)}
        selectedPatientId={selectedPatient?.patient_id}
      />

      {selectedPatient && (
        <section
          aria-labelledby="selected-patient-history"
          className="border-t border-b border-ink bg-surface p-6 space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
            <div className="flex flex-wrap items-center gap-3">
              <h2 id="selected-patient-history" className="text-h2 text-ink">
                {selectedPatient.name || selectedPatient.patient_id}
              </h2>
              <StatusChip variant="neutral" label={selectedPatient.patient_id} />
            </div>
            <Button variant="ghost" size="sm" onClick={() => setSelectedPatient(null)}>
              Close history
            </Button>
          </div>

          {historyLoading ? (
            <p role="status" className="py-4 font-mono text-meta text-ink-55">
              Loading consultation history…
            </p>
          ) : history.length === 0 ? (
            <p className="py-4 font-sans text-body text-ink-70">
              No consultations recorded for {selectedPatient.patient_id}.
            </p>
          ) : (
            <div className="divide-y divide-rule border-t border-b border-rule">
              {history.map((c, i) => {
                const score = c.confidence_score ?? 0;
                return (
                  <div key={c.session_id || i} className="py-4 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-meta text-ink-70 tabular-nums">
                        {(c.created_at || '—').slice(0, 16).replace('T', ' ')}
                      </span>
                      <StatusChip
                        variant={score >= 80 ? 'ok' : 'review'}
                        label={score >= 80 ? `${score}%` : `${score}% · Requires review`}
                      />
                    </div>
                    <p className="font-sans text-body text-ink">
                      <span className="font-medium">Assessment: </span>
                      <span className="text-ink-70">
                        {c.soap_assessment || c.soap?.assessment || '—'}
                      </span>
                    </p>
                    <p className="font-sans text-body text-ink">
                      <span className="font-medium">Plan: </span>
                      <span className="text-ink-70">{c.soap_plan || c.soap?.plan || '—'}</span>
                    </p>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      <Dialog
        open={showModal}
        onClose={() => setShowModal(false)}
        title="Register patient"
        description="Use synthetic or de-identified identifiers in demo environments."
        size="md"
        footer={
          <>
            <Button variant="secondary" onClick={() => setShowModal(false)} disabled={submitting}>
              Cancel
            </Button>
            <Button type="submit" form="add-patient-form" variant="primary" disabled={!form.patient_id.trim() || submitting}>
              {submitting ? 'Saving…' : 'Create record'}
            </Button>
          </>
        }
      >
        <form id="add-patient-form" onSubmit={handleAdd} className="space-y-4">
          <Field label="Patient ID" required>
            <TextField
              mono
              value={form.patient_id}
              onChange={(e) => setForm((p) => ({ ...p, patient_id: e.target.value }))}
              placeholder="PAT-1001"
            />
          </Field>

          <Field label="Full name">
            <TextField
              value={form.name}
              onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
              placeholder="Rohan Kulkarni"
            />
          </Field>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Field label="Age">
              <TextField
                type="number"
                mono
                value={form.age}
                onChange={(e) => setForm((p) => ({ ...p, age: e.target.value }))}
                placeholder="34"
              />
            </Field>
            <Field label="Gender">
              <TextField
                value={form.gender}
                onChange={(e) => setForm((p) => ({ ...p, gender: e.target.value }))}
                placeholder="Male / Female / Other"
              />
            </Field>
          </div>

          <Field label="Contact">
            <TextField
              value={form.contact}
              onChange={(e) => setForm((p) => ({ ...p, contact: e.target.value }))}
              placeholder="Phone or clinic extension"
            />
          </Field>

          <Field label="Clinical notes">
            <TextField
              multiline
              rows={2}
              value={form.notes}
              onChange={(e) => setForm((p) => ({ ...p, notes: e.target.value }))}
              placeholder="Baseline summary notes…"
            />
          </Field>

          {submitError ? (
            <p role="alert" className="font-sans text-meta text-accent">
              {submitError}
            </p>
          ) : null}
        </form>
      </Dialog>
    </div>
  );
}
