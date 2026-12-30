/** The partner's dashboard: how its scans are going, and every one of them. */
import { useCallback, useEffect, useState } from 'react';
import { Download, LayoutDashboard } from 'lucide-react';

import {
  getDeliveries, getFieldReport, getOpenRechecks, getOptions, getSummary, listScans, retryDelivery, saveList,
  type DashboardFilters, type Deliveries, type FieldReport, type Options, type ScanLine, type Summary,
} from '../api/partnerDashboard';
import { reason } from '../api/org';
import { useRunner } from '../lib/useRunner';
import { lastDays, shortTime, STATUS } from '../lib/scanStatus';
import NoticeLine from './NoticeLine';
import ScanChart from './ScanChart';
import ScanTable from './ScanTable';

const cell = { padding: '8px 8px' };
const TRAINING: Record<string, string> = { PENDING: 'Waiting for samples', TRAINING: 'In training', ACTIVE: 'Active', NEEDS_SAMPLES: 'Needs samples' };
type Tab = 'overview' | 'rechecks' | 'fields' | 'deliveries';
const TABS: { key: Tab; label: string }[] = [{ key: 'overview', label: 'Scans' }, { key: 'rechecks', label: 'Recheck queue' },
  { key: 'fields', label: 'Field accuracy' }, { key: 'deliveries', label: 'Result delivery' }];

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="glass-card" style={{ padding: 16 }}>
      <div className="text-muted">{label}</div>
      <div style={{ fontSize: 28, fontWeight: 650 }}>{value}</div>
      {sub && <div className="text-muted" style={{ fontSize: 12 }}>{sub}</div>}
    </div>
  );
}

function FilterBar({ value, options, onChange }: { value: DashboardFilters; options: Options | null; onChange: (f: DashboardFilters) => void }) {
  const set = (more: Partial<DashboardFilters>) => onChange({ ...value, ...more });
  const [search, setSearch] = useState(value.search ?? '');
  const pick = (label: string, name: keyof DashboardFilters, choices: { value: string; label: string }[], all = 'All') => (
    <label style={{ fontSize: 13 }}>{label}<select className="field-input" value={value[name] ?? ''} onChange={(e) => set({ [name]: e.target.value || undefined })}>
      <option value="">{all}</option>{choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}</select></label>
  );
  const documents = (options?.documents ?? []).filter((d) => !value.business_type_id || String(d.business_type_id) === value.business_type_id);
  return (
    <div className="glass-card" style={{ marginBottom: 16, padding: 16, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 10, alignItems: 'end' }}>
      <label style={{ fontSize: 13 }}>From<input className="field-input" type="date" value={value.from} max={value.to} onChange={(e) => e.target.value && set({ from: e.target.value })} /></label>
      <label style={{ fontSize: 13 }}>To<input className="field-input" type="date" value={value.to} min={value.from} onChange={(e) => e.target.value && set({ to: e.target.value })} /></label>
      {pick('Business type', 'business_type_id', (options?.business_types ?? []).map((b) => ({ value: String(b.id), label: b.name })))}
      {pick('Document', 'document_id', documents.map((d) => ({ value: String(d.id), label: `${d.business_type} · ${d.name}` })))}
      {pick('Software', 'software_id', (options?.software ?? []).map((s) => ({ value: s.id, label: s.name })))}
      {pick('Client', 'client_code', (options?.clients ?? []).map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` })))}
      {pick('Branch', 'branch_code', (options?.branches ?? []).map((b) => ({ value: b, label: b })))}
      {pick('User', 'user_code', (options?.users ?? []).map((u) => ({ value: u.code, label: u.name ? `${u.name} (${u.code})` : u.code })))}
      {pick('Status', 'status', Object.entries(STATUS).map(([k, s]) => ({ value: k, label: s.label })))}
      <form onSubmit={(e) => { e.preventDefault(); set({ search: search.trim() || undefined }); }}>
        <label style={{ fontSize: 13 }}>WAUID or reference no.<input className="field-input" type="search" placeholder="Search, then Enter" value={search}
          onChange={(e) => { setSearch(e.target.value); if (!e.target.value) set({ search: undefined }); }} /></label>
      </form>
    </div>
  );
}

function Overview({ filters, fail }: { filters: DashboardFilters; fail: (text: string) => void }) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [list, setList] = useState<{ total: number; page_size: number; scans: ScanLine[] } | null>(null);
  const [page, setPage] = useState(1);
  useEffect(() => { setPage(1); }, [filters]);
  useEffect(() => {
    let current = true;
    getSummary(filters).then((s) => { if (current) setSummary(s); }).catch((e) => { if (current) fail(reason(e, 'Could not load the dashboard.')); });
    return () => { current = false; };
  }, [filters, fail]);
  useEffect(() => {
    let current = true;
    listScans(filters, page).then((l) => { if (current) setList(l); }).catch((e) => { if (current) fail(reason(e, 'Could not load the scans.')); });
    return () => { current = false; };
  }, [filters, page, fail]);

  const t = summary?.totals;
  const pages = list ? Math.max(1, Math.ceil(list.total / list.page_size)) : 1;
  return <>
    {t && <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12, marginBottom: 16 }}>
      <Tile label="Uploaded" value={t.uploaded.toLocaleString()} />
      <Tile label="Success" value={t.success.toLocaleString()} sub={`${t.confirmed.toLocaleString()} confirmed by users`} />
      <Tile label="Recheck required" value={t.recheck_required.toLocaleString()} />
      <Tile label="Recheck in progress" value={t.recheck_in_progress.toLocaleString()} />
      <Tile label="Failed" value={t.failed.toLocaleString()} sub={t.processing ? `${t.processing} being read` : undefined} />
      <Tile label="Average accuracy" value={t.average_confidence === null ? '—' : `${t.average_confidence}%`} sub="MediScan's confidence" />
    </div>}
    {summary && summary.totals.uploaded > 0 && <ScanChart daily={summary.daily} />}
    {summary && summary.documents.length > 0 && <div className="glass-card" style={{ marginBottom: 16, overflowX: 'auto' }}>
      <h3>By document</h3>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}><th style={cell}>Business type</th><th style={cell}>Document</th><th style={cell}>Uploaded</th><th style={cell}>Success</th>
          <th style={cell}>Recheck</th><th style={cell}>Failed</th><th style={cell}>Accuracy</th><th style={cell}>Field with most errors</th></tr></thead>
        <tbody>{summary.documents.map((d) => <tr key={d.document_id} style={{ borderTop: '1px solid var(--border-glass)' }}>
          <td style={cell}>{d.business_type}</td><td style={cell}>{d.document}</td><td style={cell}>{d.uploaded}</td><td style={cell}>{d.success}</td><td style={cell}>{d.recheck}</td><td style={cell}>{d.failed}</td>
          <td style={cell}>{d.average_confidence === null ? '—' : `${d.average_confidence}%`}</td><td style={cell}>{d.worst_field ? `${d.worst_field} (${d.worst_field_errors})` : '—'}</td></tr>)}</tbody>
      </table>
    </div>}
    <div className="glass-card">
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
        <h3>Scans{list ? ` (${list.total.toLocaleString()})` : ''}</h3>
        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
          {(['xlsx', 'csv'] as const).map((kind) => <button key={kind} className="btn-secondary" disabled={!list?.total}
            onClick={() => saveList(filters, kind).catch(() => fail('Could not make the file.'))}><Download size={14} /> {kind === 'xlsx' ? 'Excel' : 'CSV'}</button>)}
        </div>
      </div>
      {list && <ScanTable scans={list.scans} empty="No scans match these filters." />}
      {pages > 1 && <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 12 }}>
        <button className="btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page} of {pages}</span>
        <button className="btn-secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>}
    </div>
  </>;
}

function Rechecks({ environment, fail }: { environment: string; fail: (text: string) => void }) {
  const [scans, setScans] = useState<ScanLine[] | null>(null);
  useEffect(() => { getOpenRechecks(environment).then(setScans).catch(() => fail('Could not load the queue.')); }, [environment, fail]);
  return <div className="glass-card">
    <p className="text-muted" style={{ marginTop: 0 }}>Results in doubt that nobody has settled yet, and rechecks still running. The longest wait is first, whatever the dates above.</p>
    {scans && <ScanTable scans={scans} waiting empty="Nothing is waiting." />}
  </div>;
}

function Fields({ filters, fail }: { filters: DashboardFilters; fail: (text: string) => void }) {
  const [rows, setRows] = useState<FieldReport[] | null>(null);
  useEffect(() => { getFieldReport(filters).then(setRows).catch(() => fail('Could not load the report.')); }, [filters, fail]);
  if (!rows) return null;
  return <div className="glass-card" style={{ overflowX: 'auto' }}>
    <p className="text-muted" style={{ marginTop: 0 }}>How often each field was read with nothing to put right, the most troublesome first.</p>
    {rows.length === 0 ? <p className="text-muted">No scans match these filters.</p> : (
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}><th style={cell}>Field</th><th style={cell}>Document</th><th style={cell}>Right first time</th><th style={cell}>Values</th><th style={cell}>Missing</th>
          <th style={cell}>Low confidence</th><th style={cell}>Not valid</th><th style={cell}>Corrected</th><th style={cell}>Training</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={`${r.business_type}${r.document}${r.field}`} style={{ borderTop: '1px solid var(--border-glass)' }}>
          <td style={cell}>{r.field}</td><td style={cell}>{r.business_type} · {r.document}</td><td style={cell}>{r.right === null ? '—' : `${r.right}%`}</td><td style={cell}>{r.values}</td><td style={cell}>{r.missing}</td>
          <td style={cell}>{r.low_confidence}</td><td style={cell}>{r.invalid}</td><td style={cell}>{r.corrected}</td>
          <td style={cell}>{r.training ? `${TRAINING[r.training]}${r.training_accuracy === null ? '' : ` · ${r.training_accuracy}%`}` : '—'}</td></tr>)}</tbody>
      </table>
    )}
  </div>;
}

function Delivery({ environment, admin }: { environment: string; admin: boolean }) {
  const [data, setData] = useState<Deliveries | null>(null);
  const load = useCallback(async () => setData(await getDeliveries(environment)), [environment]);
  const { notice, setNotice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setNotice({ text: 'Could not load the deliveries.', ok: false })); }, [load, setNotice]);
  if (!data) return <NoticeLine notice={notice} />;
  return <>
    <NoticeLine notice={notice} />
    <div className="glass-card" style={{ marginBottom: 16 }}>
      <h3>Results your server has not read ({data.unread.length})</h3>
      <ScanTable scans={data.unread} waiting empty="Your server has read every finished result." />
    </div>
    <div className="glass-card" style={{ overflowX: 'auto' }}>
      <h3>Webhook callbacks</h3>
      <p className="text-muted" style={{ marginTop: -8 }}>{data.counts.delivered} delivered, {data.counts.pending} waiting for another try, {data.counts.failed} given up.</p>
      {data.webhooks.length > 0 && <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}><th style={cell}>WAUID</th><th style={cell}>Event</th><th style={cell}>Status</th><th style={cell}>Tries</th><th style={cell}>Last answer</th><th style={cell}>Next try</th><th /></tr></thead>
        <tbody>{data.webhooks.map((w) => <tr key={w.id} style={{ borderTop: '1px solid var(--border-glass)' }}>
          <td style={{ ...cell, overflowWrap: 'anywhere' }}>{w.wauid}</td><td style={cell}>{w.event.replaceAll('_', ' ').toLowerCase()}</td>
          <td style={cell}>{w.status === 'DELIVERED' ? 'Delivered' : w.status === 'PENDING' ? 'Waiting' : 'Given up'}</td><td style={cell}>{w.attempts}</td>
          <td style={cell}>{[w.http_status && `HTTP ${w.http_status}`, w.error].filter(Boolean).join(' · ') || '—'}</td><td style={cell}>{shortTime(w.next_try_at)}</td>
          <td style={{ ...cell, textAlign: 'right' }}>{admin && w.status !== 'DELIVERED' && <button className="btn-secondary" onClick={() => run(() => retryDelivery(w.id), 'Sent again.')}>Send again</button>}</td></tr>)}</tbody>
      </table>}
    </div>
  </>;
}

export default function PartnerDashboard({ admin }: { admin: boolean }) {
  const [filters, setFilters] = useState<DashboardFilters>({ ...lastDays(30), environment: 'LIVE' });
  const [options, setOptions] = useState<Options | null>(null);
  const [tab, setTab] = useState<Tab>('overview');
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { getOptions().then(setOptions).catch(() => setOptions(null)); }, []);
  const change = (f: DashboardFilters) => { setError(null); setFilters(f); };

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><LayoutDashboard size={24} /> Dashboard</h1>
        <div role="group" aria-label="Environment" style={{ display: 'flex', gap: 6, alignSelf: 'center' }}>
          {(['LIVE', 'UAT'] as const).map((e) => <button key={e} className={filters.environment === e ? 'btn-primary' : 'btn-secondary'} aria-pressed={filters.environment === e}
            onClick={() => change({ ...filters, environment: e })}>{e === 'LIVE' ? 'Live' : 'UAT tests'}</button>)}
        </div>
      </div>
      <div role="tablist" style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 14 }}>
        {TABS.map((t) => <button key={t.key} role="tab" aria-selected={tab === t.key} className={tab === t.key ? 'btn-primary' : 'btn-secondary'} onClick={() => { setError(null); setTab(t.key); }}>{t.label}</button>)}
      </div>
      <NoticeLine notice={error ? { text: error, ok: false } : null} />
      {(tab === 'overview' || tab === 'fields') && <FilterBar value={filters} options={options} onChange={change} />}
      {tab === 'overview' && <Overview filters={filters} fail={setError} />}
      {tab === 'rechecks' && <Rechecks environment={filters.environment} fail={setError} />}
      {tab === 'fields' && <Fields filters={filters} fail={setError} />}
      {tab === 'deliveries' && <Delivery environment={filters.environment} admin={admin} />}
    </div>
  );
}
