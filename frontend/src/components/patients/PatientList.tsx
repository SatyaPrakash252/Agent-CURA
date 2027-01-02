'use client';

import React, { useState } from 'react';
import Button from '@/components/ui/Button';
import TextField from '@/components/ui/TextField';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import type { PatientResponse } from '@/types';

interface PatientListProps {
  patients: PatientResponse[];
  isLoading: boolean;
  onSearch: (query: string) => void;
  onAddNew: () => void;
  onSelectPatient?: (patient: PatientResponse) => void;
  selectedPatientId?: string | null;
}

export default function PatientList({
  patients,
  isLoading,
  onSearch,
  onAddNew,
  onSelectPatient,
  selectedPatientId,
}: PatientListProps) {
  const [query, setQuery] = useState('');

  const handleSearchChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = e.target.value;
    setQuery(val);
    onSearch(val);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
        <div className="flex-1">
          <label htmlFor="patient-search" className="sr-only">
            Search patients by identifier or name
          </label>
          <TextField
            id="patient-search"
            type="search"
            value={query}
            onChange={handleSearchChange}
            placeholder="Search by patient ID or name…"
          />
        </div>
        <Button variant="primary" onClick={onAddNew}>
          Register patient
        </Button>
      </div>

      <Table regionLabel="Registered patients">
        <TableCaption srOnly>Organization patient directory</TableCaption>
        <TableHead>
          <TableRow>
            <TableHeaderCell>Patient ID</TableHeaderCell>
            <TableHeaderCell>Full name</TableHeaderCell>
            <TableHeaderCell numeric>Age</TableHeaderCell>
            <TableHeaderCell>Gender</TableHeaderCell>
            <TableHeaderCell numeric>Consultations</TableHeaderCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {isLoading ? (
            <TableRow>
              <TableCell colSpan={5} className="py-8 text-center font-mono text-meta text-ink-55">
                Loading patient directory…
              </TableCell>
            </TableRow>
          ) : patients.length === 0 ? (
            <TableRow>
              <TableCell colSpan={5} className="py-8 text-center font-sans text-body text-ink-70">
                {query.trim()
                  ? `No patients matched "${query.trim()}".`
                  : 'No patients registered for this organization yet.'}
              </TableCell>
            </TableRow>
          ) : (
            patients.map((p) => {
              const selected = selectedPatientId === p.patient_id;
              return (
                <TableRow
                  key={p.patient_id}
                  interactive
                  onClick={() => onSelectPatient?.(p)}
                  className={selected ? 'bg-paper' : undefined}
                >
                  <TableCell mono className="whitespace-nowrap font-medium">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectPatient?.(p);
                      }}
                      className="text-left underline-offset-4 hover:underline"
                    >
                      {p.patient_id}
                    </button>
                  </TableCell>
                  <TableCell>{p.name || '—'}</TableCell>
                  <TableCell numeric>{p.age != null ? String(p.age) : '—'}</TableCell>
                  <TableCell className="text-ink-70">{p.gender || '—'}</TableCell>
                  <TableCell numeric>{String(p.consultation_count ?? 0)}</TableCell>
                </TableRow>
              );
            })
          )}
        </TableBody>
      </Table>
    </div>
  );
}
