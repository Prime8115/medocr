/** One scan in full: the document beside what was read from it, its rechecks and where it came from. */
import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Download } from 'lucide-react';

import { getScan, locateValue, saveFile, saveScan, scanPage, type ScanDetail } from '../api/partnerDashboard';
import type { ScanValue } from '../api/scans';
import { CORRECTED_BY, FIELD_STATUS, shortTime } from '../lib/scanStatus';
import NoticeLine from './NoticeLine';
import PageViewer, { type Box } from './PageViewer';
import { StatusMark } from './ScanTable';

const cell = { padding: '6px 8px', verticalAlign: 'top' as const };
const MARK: Record<string, string> = { LOW_CONFIDENCE: '#fbb315', MISSING: '#fbb315', INVALID: '#dc3c3d', CORRECTED: '#a5b4fc' };
type Tab = 'result' | 'history' | 'info';

function Value({ f, row, chosen, onPick }: { f: ScanValue; row: number | null; chosen: boolean; onPick: (id: number, row: number | null) => void }) {
  const note = [f.fieldStatus !== 'OK' && (f.fieldStatus !== 'MISSING' || f.mandatory) && FIELD_STATUS[f.fieldStatus],
    f.correctedBy && `by ${CORRECTED_BY[f.correctedBy] ?? f.correctedBy}`, f.previousValue && `was ${f.previousValue}`].filter(Boolean).join(', ');
  return (
    <div>
      {f.value === null ? <span className="text-muted">—</span> : (
        <button onClick={() => onPick(f.fieldId, row)} title="Show it on the page" style={{ background: chosen ? 'rgba(245, 158, 11, 0.25)' : 'none', border: 'none', color: 'inherit', font: 'inherit',
          padding: '1px 4px', margin: '0 -4px', borderRadius: 4, cursor: 'pointer', textAlign: 'left' }}>{f.value}</button>
      )}
      {note && <div style={{ fontSize: 12, color: MARK[f.fieldStatus] ?? 'var(--text-secondary)' }}>{note}</div>}
    </div>
  );
}

export default function PartnerScan() {
  const id = Number(useParams().scanId);
  const [scan, setScan] = useState<ScanDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('result');
  const [picked, setPicked] = useState<{ id: number; row: number | null } | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [place, setPlace] = useState<string | null>(null);
  const load = useCallback((page: number) => scanPage(id, page), [id]);
  useEffect(() => { getScan(id).then(setScan).catch(() => setError('Could not load this scan.')); }, [id]);

  async function pick(fieldId: number, row: number | null) {
    setPicked({ id: fieldId, row });
    setBox(null);
    setPlace('Looking for it on the page…');
    try {
      const found = await locateValue(id, fieldId, row);
      setBox(found);
      setPlace(found ? null : 'Its place on the page could not be found.');
    } catch {
      setPlace('Its place on the page could not be found.');
    }
  }
  const save = (action: () => Promise<void>) => action().catch(() => setError('Could not make the file.'));

  if (!scan) return <NoticeLine notice={error ? { text: error, ok: false } : null} />;
  const isPicked = (f: ScanValue, row: number | null) => picked?.id === f.fieldId && picked.row === row;
  const extra = Object.entries(scan.info.extra ?? {});
  const facts: [string, string | null][] = [['Software', scan.software], ['Client', `${scan.client_code} · ${scan.client ?? ''}`], ['Branch', scan.branch], ['User', [scan.info.user_name, scan.info.user_code].filter(Boolean).join(' · ')],
    ['Machine', scan.info.machine], ['Reference no.', scan.reference_no], ['Financial year', scan.info.financial_year], ['API key', scan.info.api_key], ['Sent from', scan.info.request_ip],
    ['Result read by your server', scan.fetched_at ? shortTime(scan.fetched_at) : 'Not yet'], ...extra.map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)] as [string, string])];
  return (
    <div>
      <Link to="/partner/dashboard" className="text-muted">← Dashboard</Link>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', alignItems: 'flex-start' }}>
        <div>
          <h1 style={{ marginBottom: 4, overflowWrap: 'anywhere', fontSize: 24 }}>{scan.wauid}</h1>
          <p className="text-muted" style={{ marginTop: 0 }}>{scan.business_type} · {scan.document} · {scan.pages ?? 1} page(s) · uploaded {shortTime(scan.uploaded_at)}</p>
          <p style={{ margin: 0 }}><StatusMark status={scan.status} />{scan.confidence !== null && ` · ${scan.confidence}%`}
            {scan.confirmed && ` · by ${scan.confirmed.by ?? 'a user'}, ${shortTime(scan.confirmed.at)}${scan.confirmed.voucher_no ? `, voucher ${scan.confirmed.voucher_no}` : ''}`}</p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {scan.file && <button className="btn-secondary" onClick={() => save(() => saveFile(scan))}><Download size={14} /> File</button>}
          <button className="btn-secondary" onClick={() => save(() => saveScan(scan, 'json'))}><Download size={14} /> JSON</button>
          <button className="btn-secondary" onClick={() => save(() => saveScan(scan, 'xlsx'))}><Download size={14} /> Excel</button>
        </div>
      </div>
      <NoticeLine notice={error ? { text: error, ok: false } : null} />
      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start', marginTop: 14 }}>
        <div style={{ flex: '1 1 380px', minWidth: 0 }}>
          <PageViewer load={load} box={box} />
          {place && <p role="status" className="text-muted">{place}</p>}
        </div>
        <div className="glass-card" style={{ flex: '1 1 440px', minWidth: 0 }}>
          <div role="tablist" style={{ display: 'flex', gap: 6, marginBottom: 14, flexWrap: 'wrap' }}>
            {([['result', 'Result'], ['history', `Recheck history (${scan.history.length})`], ['info', 'Software info']] as [Tab, string][]).map(([k, label]) => (
              <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(k)}>{label}</button>))}
          </div>
          {tab === 'result' && (scan.result ? <>
            {scan.status === 'RECHECK_IN_PROGRESS' && <p className="text-muted">A recheck is running. These are the values of attempt {scan.result_attempt}.</p>}
            <p className="text-muted" style={{ marginTop: 0 }}>Choose a value to see where it stands on the page.</p>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
              <tbody>{scan.result.header.map((f) => <tr key={f.fieldId} style={{ borderTop: '1px solid var(--border-glass)' }}>
                <td style={{ ...cell, width: '35%' }}>{f.name ?? f.fieldName}{f.mandatory && <span className="text-muted"> *</span>}</td>
                <td style={cell}><Value f={f} row={null} chosen={isPicked(f, null)} onPick={pick} /></td>
                <td style={{ ...cell, textAlign: 'right' }} className="text-muted">{f.value !== null && f.confidence !== null ? `${Math.round(f.confidence)}%` : ''}</td></tr>)}</tbody>
            </table>
            {scan.result.details.length > 0 && <div style={{ overflowX: 'auto', marginTop: 14 }}>
              <table style={{ borderCollapse: 'collapse', fontSize: 13 }}>
                <thead><tr className="text-muted" style={{ textAlign: 'left' }}><th style={cell}>#</th>{scan.result.details[0].fields.map((f) => <th key={f.fieldId} style={cell}>{f.name ?? f.fieldName}</th>)}</tr></thead>
                <tbody>{scan.result.details.map((r) => <tr key={r.rowNo} style={{ borderTop: '1px solid var(--border-glass)' }}><td style={cell}>{r.rowNo}</td>
                  {r.fields.map((f) => <td key={f.fieldId} style={cell}><Value f={f} row={r.rowNo} chosen={isPicked(f, r.rowNo)} onPick={pick} /></td>)}</tr>)}</tbody>
              </table>
            </div>}
            {scan.result.validations.filter((v) => !v.fieldId).map((v) => <p key={v.code + v.message} style={{ color: '#fbb315', fontSize: 13 }}>{v.message ?? v.code}</p>)}
          </> : <p>{scan.error ?? 'The document is being read.'}</p>)}
          {tab === 'history' && (scan.history.length === 0 ? <p className="text-muted">No recheck was asked for.</p> : scan.history.map((h) => (
            <div key={h.id} style={{ borderTop: '1px solid var(--border-glass)', padding: '10px 0' }}>
              <strong>Attempt {h.attempt_no}: {h.level === 'DOCUMENT' ? 'whole document' : h.asked.map((a) => `${a.name}${a.row ? ` (row ${a.row})` : ''}`).join(', ')}</strong>
              <div className="text-muted">{h.by ?? 'Someone'} · {shortTime(h.at)}{h.reason ? ` · “${h.reason}”` : ''}</div>
              <div style={{ fontSize: 14, marginTop: 6 }}>{h.status === 'OPEN' ? "Waiting for MediScan's review" : h.status === 'IN_PROGRESS' ? 'Being checked' : h.changes.length === 0 ? `Finished ${shortTime(h.completed_at)}; nothing changed` : <>
                {h.changes.map((c, i) => <div key={i}>{c.name ?? c.fieldName}{c.rowNo ? ` (row ${c.rowNo})` : ''}: {c.previousValue ?? 'missing'} → {c.value ?? 'none'}{c.correctedBy && <span className="text-muted"> by {CORRECTED_BY[c.correctedBy] ?? c.correctedBy}</span>}</div>)}
              </>}</div>
            </div>
          )))}
          {tab === 'info' && <dl style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '8px 16px', margin: 0, fontSize: 14 }}>
            {facts.filter(([, v]) => v).map(([k, v]) => <div key={k} style={{ display: 'contents' }}><dt className="text-muted">{k}</dt><dd style={{ margin: 0, overflowWrap: 'anywhere' }}>{v}</dd></div>)}</dl>}
        </div>
      </div>
    </div>
  );
}
