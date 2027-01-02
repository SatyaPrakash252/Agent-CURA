'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import Button from '@/components/ui/Button';
import CopyButton from '@/components/ui/CopyButton';
import Dialog from '@/components/ui/Dialog';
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
import { ToastContainer } from '@/components/ui/Toast';
import { WarningIcon } from '@/components/icons';
import { useAuth } from '@/hooks/useAuth';
import { useToast } from '@/hooks/useToast';
import { authFetch } from '@/lib/authClient';
import { API_V1 } from '@/lib/constants';

interface DBTable {
  name: string;
  rows: number;
  mode: string;
}

type DbRow = Record<string, unknown>;

export default function DatabaseExplorerPage() {
  const { user } = useAuth();
  const { toasts, dismissToast, success: toastSuccess, error: toastError } = useToast();

  const [tables, setTables] = useState<DBTable[]>([]);
  const [activeTable, setActiveTable] = useState<string>('patients');
  const [rows, setRows] = useState<DbRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [tablesLoading, setTablesLoading] = useState(true);
  const [accessNotice, setAccessNotice] = useState<string | null>(null);

  const [search, setSearch] = useState('');
  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{ table: string; id: unknown } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [jsonViewerData, setJsonViewerData] = useState<{ title: string; json: unknown } | null>(
    null
  );

  const fetchTables = useCallback(async () => {
    setTablesLoading(true);
    try {
      const res = await authFetch(`${API_V1}/database/tables`);
      if (res.ok) {
        const list = (await res.json()) as DBTable[];
        setTables(list);
        setAccessNotice(null);
      } else if (res.status === 404) {
        setTables([]);
        setAccessNotice('Database explorer endpoints return 404 when APP_ENV=production.');
      } else if (res.status === 403 || res.status === 401) {
        setTables([]);
        setAccessNotice('Administrator role is required to inspect database tables.');
      } else {
        setAccessNotice(`Failed to load table metadata (${res.status}).`);
      }
    } catch {
      setAccessNotice('Network error while connecting to /api/v1/database/tables.');
    } finally {
      setTablesLoading(false);
    }
  }, []);

  const fetchTableRows = useCallback(
    async (tableName: string) => {
      if (!tableName || accessNotice) return;
      setLoading(true);
      setExpandedRowId(null);
      try {
        const res = await authFetch(`${API_V1}/database/tables/${tableName}?limit=100`);
        if (res.ok) {
          setRows((await res.json()) as DbRow[]);
        } else {
          setRows([]);
          if (res.status !== 404 && res.status !== 403) {
            toastError(`Failed to fetch records (${res.status}).`);
          }
        }
      } catch {
        setRows([]);
        toastError('Network error reading database table.');
      } finally {
        setLoading(false);
      }
    },
    [accessNotice, toastError]
  );

  useEffect(() => {
    void fetchTables();
  }, [fetchTables]);

  useEffect(() => {
    if (activeTable && tables.length > 0) {
      void fetchTableRows(activeTable);
    }
  }, [activeTable, tables.length, fetchTableRows]);

  const handleDeleteRow = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      const res = await authFetch(
        `${API_V1}/database/tables/${deleteTarget.table}/${deleteTarget.id}`,
        {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json' },
        }
      );

      if (res.ok) {
        toastSuccess('Record deleted.');
        setDeleteTarget(null);
        void fetchTables();
        void fetchTableRows(activeTable);
      } else {
        const err = await res.json().catch(() => ({ detail: 'Administrator access required.' }));
        toastError(err.detail || 'Delete failed.');
      }
    } catch {
      toastError('Network error during record deletion.');
    } finally {
      setDeleting(false);
    }
  };

  const viewJson = (title: string, rawVal: unknown) => {
    let parsed: unknown = rawVal;
    if (typeof rawVal === 'string') {
      try {
        parsed = JSON.parse(rawVal);
      } catch {
        parsed = { text: rawVal };
      }
    }
    setJsonViewerData({ title, json: parsed });
  };

  const filteredRows = useMemo(() => {
    if (!search.trim()) return rows;
    const q = search.toLowerCase();
    return rows.filter((r) =>
      Object.values(r).some((v) => {
        if (v == null) return false;
        if (typeof v === 'object') return JSON.stringify(v).toLowerCase().includes(q);
        return String(v).toLowerCase().includes(q);
      })
    );
  }, [rows, search]);

  const columns = useMemo(() => {
    if (filteredRows.length === 0) return ['id'];
    return Object.keys(filteredRows[0]).slice(0, 5);
  }, [filteredRows]);

  const activeTableMetadata = tables.find((t) => t.name === activeTable);

  return (
    <div className="space-y-8">
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />

      <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 border-b border-ink pb-4">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <StatusChip variant="neutral" label="Admin · Non-production only" />
            <span className="font-mono text-meta text-ink-70">
              Engine: {activeTableMetadata?.mode || 'PostgreSQL (Supabase)'}
            </span>
          </div>
          <h1 className="text-h1 text-ink">Database explorer</h1>
        </div>
        <Button
          variant="secondary"
          onClick={() => {
            void fetchTables();
            void fetchTableRows(activeTable);
          }}
        >
          Refresh tables
        </Button>
      </div>

      {accessNotice ? (
        <div
          role="alert"
          className="border border-accent bg-surface p-6 space-y-2"
        >
          <p className="flex items-center gap-2 font-mono text-meta font-medium text-accent">
            <WarningIcon size={16} />
            <span>Endpoint unavailable</span>
          </p>
          <p className="font-sans text-body text-ink-70">{accessNotice}</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-8">
          <aside aria-label="Database tables" className="lg:col-span-3 space-y-3">
            <h2 className="font-mono text-meta font-medium text-ink">Tables</h2>
            {tablesLoading ? (
              <p role="status" className="font-mono text-meta text-ink-55">
                Loading tables…
              </p>
            ) : (
              <div className="border-t border-l border-ink bg-surface">
                {tables.map((t) => {
                  const active = t.name === activeTable;
                  return (
                    <button
                      key={t.name}
                      type="button"
                      onClick={() => setActiveTable(t.name)}
                      className={`w-full min-h-[44px] flex items-center justify-between border-r border-b border-ink px-3 py-2 font-mono text-meta text-left transition-colors duration-state ease-ui ${
                        active ? 'bg-ink text-paper' : 'bg-surface text-ink hover:bg-paper'
                      }`}
                    >
                      <span className="truncate">{t.name}</span>
                      <span className="tabular-nums shrink-0 ml-2">{t.rows}</span>
                    </button>
                  );
                })}
              </div>
            )}
          </aside>

          <div className="lg:col-span-9 space-y-4">
            <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
              <div className="flex-1">
                <label htmlFor="db-row-filter" className="sr-only">
                  Filter rows in {activeTable}
                </label>
                <TextField
                  id="db-row-filter"
                  type="search"
                  mono
                  placeholder={`Filter rows in ${activeTable} (${activeTableMetadata?.rows ?? 0} total)…`}
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </div>
              {search ? (
                <Button variant="secondary" onClick={() => setSearch('')}>
                  Clear
                </Button>
              ) : null}
            </div>

            <Table regionLabel={`Rows in ${activeTable}`}>
              <TableCaption srOnly>
                Rows returned by /api/v1/database/tables/{activeTable}
              </TableCaption>
              <TableHead>
                <TableRow>
                  {columns.map((col) => (
                    <TableHeaderCell key={col}>{col}</TableHeaderCell>
                  ))}
                  <TableHeaderCell className="text-right">Actions</TableHeaderCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {loading ? (
                  <TableRow>
                    <TableCell
                      colSpan={columns.length + 1}
                      className="py-8 text-center font-mono text-meta text-ink-55"
                    >
                      Querying {activeTable}…
                    </TableCell>
                  </TableRow>
                ) : filteredRows.length === 0 ? (
                  <TableRow>
                    <TableCell
                      colSpan={columns.length + 1}
                      className="py-8 text-center font-sans text-body text-ink-70"
                    >
                      No rows found in {activeTable}.
                    </TableCell>
                  </TableRow>
                ) : (
                  filteredRows.map((r, idx) => {
                    const rowKey = String(r.id ?? r.session_id ?? idx);
                    const expanded = expandedRowId === rowKey;
                    return (
                      <React.Fragment key={rowKey}>
                        <TableRow>
                          {columns.map((col) => {
                            const val = r[col];
                            const formatted =
                              val == null
                                ? '—'
                                : typeof val === 'object'
                                ? JSON.stringify(val)
                                : String(val);
                            return (
                              <TableCell key={col} mono className="max-w-[200px] truncate">
                                <span title={formatted}>{formatted}</span>
                              </TableCell>
                            );
                          })}
                          <TableCell className="text-right">
                            <div className="inline-flex items-center justify-end gap-2">
                              <Button
                                variant="secondary"
                                size="sm"
                                aria-expanded={expanded}
                                onClick={() => setExpandedRowId(expanded ? null : rowKey)}
                              >
                                {expanded ? 'Hide' : 'JSON'}
                              </Button>
                              {user?.role === 'admin' && r.id != null ? (
                                <Button
                                  variant="danger"
                                  size="sm"
                                  onClick={() =>
                                    setDeleteTarget({ table: activeTable, id: r.id })
                                  }
                                >
                                  Delete
                                </Button>
                              ) : null}
                            </div>
                          </TableCell>
                        </TableRow>

                        {expanded && (
                          <TableRow>
                            <TableCell colSpan={columns.length + 1} className="bg-paper p-4">
                              <div className="space-y-3">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <span className="font-mono text-meta text-ink-70">
                                    Row payload ({rowKey})
                                  </span>
                                  <div className="flex items-center gap-2">
                                    <CopyButton
                                      value={JSON.stringify(r, null, 2)}
                                      label="Copy JSON"
                                    />
                                    <Button
                                      variant="secondary"
                                      size="sm"
                                      onClick={() => viewJson(`Row ${rowKey} JSON`, r)}
                                    >
                                      Open modal
                                    </Button>
                                  </div>
                                </div>
                                <pre className="border border-rule bg-surface p-4 font-mono text-micro text-ink overflow-x-auto max-h-[260px]">
                                  <code>{JSON.stringify(r, null, 2)}</code>
                                </pre>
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
        </div>
      )}

      <Dialog
        open={jsonViewerData !== null}
        onClose={() => setJsonViewerData(null)}
        title={jsonViewerData?.title || 'Row inspector'}
        size="lg"
        footer={
          <Button variant="primary" onClick={() => setJsonViewerData(null)}>
            Close
          </Button>
        }
      >
        {jsonViewerData ? (
          <div className="space-y-3">
            <CopyButton
              value={JSON.stringify(jsonViewerData.json, null, 2)}
              label="Copy JSON"
            />
            <pre className="border border-rule bg-paper p-4 font-mono text-micro text-ink overflow-auto max-h-[440px]">
              <code>{JSON.stringify(jsonViewerData.json, null, 2)}</code>
            </pre>
          </div>
        ) : null}
      </Dialog>

      <Dialog
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        title="Confirm record deletion"
        size="sm"
        footer={
          <>
            <Button variant="secondary" onClick={() => setDeleteTarget(null)} disabled={deleting}>
              Cancel
            </Button>
            <Button variant="danger" onClick={() => void handleDeleteRow()} disabled={deleting}>
              {deleting ? 'Deleting…' : 'Delete row'}
            </Button>
          </>
        }
      >
        {deleteTarget ? (
          <div className="space-y-3">
            <p className="font-sans text-body text-ink">
              Delete row <span className="font-mono font-medium">#{String(deleteTarget.id)}</span> from{' '}
              <span className="font-mono font-medium">{deleteTarget.table}</span>?
            </p>
            <p className="flex items-start gap-2 font-sans text-meta text-accent">
              <WarningIcon size={16} className="shrink-0 mt-px" />
              <span>Requires review — deletion cascades to dependent normalized records.</span>
            </p>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
