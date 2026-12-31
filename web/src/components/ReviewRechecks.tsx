/**
 * MediScan's own review queue: rechecks a partner asked for that the automatic
 * recheck left in doubt. A reviewer compares the reading with the document,
 * corrects it and finishes the recheck (docs/PARTNER_API.md).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { ClipboardCheck } from 'lucide-react';

import { completeReview, getReview, listReviews, reviewPage, waited, type Review, type ReviewDetail, type ScanValue } from '../api/scans';
import { useRunner } from '../lib/useRunner';
import NoticeLine from './NoticeLine';
import PageViewer from './PageViewer';

const cell = { padding: '8px 8px', verticalAlign: 'top' as const };
const key = (row: number | null, id: number) => `${row ?? 'h'}:${id}`;
const DOUBT: Partial<Record<ScanValue['fieldStatus'], string>> = { LOW_CONFIDENCE: 'Unsure', MISSING: 'Missing', INVALID: 'Not valid' };

function Reviewer({ detail, done }: { detail: ReviewDetail; done: (action: () => Promise<unknown>, said: string) => Promise<boolean> }) {
  const [edits, setEdits] = useState<Record<string, string>>({});
  const asked = useMemo(() => new Map(detail.asked.map((a) => [key(a.rowNo, a.fieldId), a])), [detail]);
  const [added, setAdded] = useState(0);
  const load = useCallback((page: number) => reviewPage(detail.id, page), [detail.id]);

  const columns = detail.result.details[0]?.fields ?? [];
  // Rows the reading missed, for the reviewer to fill in.
  const rows = [...detail.result.details, ...Array.from({ length: added }, (_, i) => ({ rowNo: detail.result.details.length + i + 1,
    fields: columns.map((c) => ({ ...c, value: null, confidence: null, fieldStatus: 'MISSING' as const, mandatory: false })) }))];

  function input(row: number | null, f: ScanValue) {
    const k = key(row, f.fieldId);
    const wanted = asked.get(k);
    const doubt = DOUBT[f.fieldStatus] && (f.value !== null || f.mandatory || wanted) ? DOUBT[f.fieldStatus] : null;
    const name = f.name ?? f.fieldName;
    return (
      <div>
        <input className="field-input" aria-label={row === null ? name : `${name}, row ${row}`} value={edits[k] ?? f.value ?? ''}
          style={{ borderLeftColor: k in edits ? 'var(--success)' : doubt ? 'var(--warning)' : wanted ? 'var(--primary-color)' : undefined,
            // A product's name has to be read in full to be compared.
            minWidth: row !== null && (f.value ?? '').length > 12 ? `${Math.min(34, f.value!.length + 5)}ch` : 90 }}
          onChange={(e) => setEdits({ ...edits, [k]: e.target.value })} />
        {(doubt || wanted) && <div className="text-muted" style={{ fontSize: 12 }}>
          {[doubt && f.confidence ? `${doubt} (${f.confidence}%)` : doubt, wanted && 'User asked', wanted?.userValue && `User says ${wanted.userValue}`].filter(Boolean).join(' · ')}
        </div>}
      </div>
    );
  }

  async function finish() {
    const changed = (row: number | null, fields: ScanValue[]) => fields.filter((f) => key(row, f.fieldId) in edits)
      .map((f) => ({ field_id: f.fieldId, value: edits[key(row, f.fieldId)].trim() || null }));
    await done(() => completeReview(detail.id, {
      header: changed(null, detail.result.header),
      details: rows.map((r) => ({ row_no: r.rowNo, fields: changed(r.rowNo, r.fields) })).filter((r) => r.fields.length),
    }), `${detail.wauid} finished. ${detail.partner} has the result.`);
  }

  return (
    <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
      <div style={{ flex: '1 1 380px', minWidth: 0 }}><PageViewer load={load} /></div>
      <div className="glass-card" style={{ flex: '1 1 420px', minWidth: 0 }}>
        <h3 style={{ overflowWrap: 'anywhere' }}>{detail.wauid}</h3>
        <p className="text-muted" style={{ marginTop: -8 }}>
          {detail.partner} · {detail.business_type} › {detail.document} · {detail.client_code}{detail.reason ? ` · “${detail.reason}”` : ''}
        </p>
        <p style={{ fontSize: 14 }}>
          Compare every marked value with the page and correct what is wrong. A marked value you leave is sent as checked.
        </p>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
          {detail.result.header.map((f) => <div key={f.fieldId}><span style={{ fontSize: 13 }}>{f.name ?? f.fieldName}</span>{input(null, f)}</div>)}
        </div>
        {columns.length > 0 && <div style={{ overflowX: 'auto', marginTop: 16 }}>
          <table style={{ borderCollapse: 'collapse', fontSize: 13 }}>
            <thead><tr className="text-muted" style={{ textAlign: 'left' }}><th style={cell}>#</th>{columns.map((c) => <th key={c.fieldId} style={cell}>{c.name ?? c.fieldName}</th>)}</tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.rowNo}><td style={cell}>{r.rowNo}</td>{r.fields.map((f) => <td key={f.fieldId} style={cell}>{input(r.rowNo, f)}</td>)}</tr>
            ))}</tbody>
          </table>
          <button className="btn-secondary" style={{ marginTop: 8 }} onClick={() => setAdded(added + 1)}>Add a row it missed</button>
        </div>}
        {detail.result.validations.filter((v) => !v.fieldId).map((v) => <p key={v.code + v.message} style={{ color: 'var(--warning)', fontSize: 13 }}>{v.message ?? v.code}</p>)}
        <button className="btn-primary" style={{ marginTop: 16 }} onClick={finish}>Finish recheck</button>
      </div>
    </div>
  );
}

export default function ReviewRechecks() {
  const [queue, setQueue] = useState<Review[] | null>(null);
  const [open, setOpen] = useState<ReviewDetail | null>(null);
  const load = useCallback(async () => setQueue(await listReviews()), []);
  const { notice, setNotice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setNotice({ text: 'Could not load the queue.', ok: false })); }, [load, setNotice]);

  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><ClipboardCheck size={24} /> Partner rechecks</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        Documents a partner asked to have checked again and MediScan could not settle by itself. The longest wait is first.
        Partners are added to this queue under ERP partners.
      </p>
      <NoticeLine notice={notice} />
      {open ? <>
        <button className="btn-secondary" style={{ marginBottom: 12 }} onClick={() => setOpen(null)}>← Queue</button>
        <Reviewer key={open.id} detail={open} done={async (action, said) => {
          const ok = await run(action, said);
          if (ok) setOpen(null);
          return ok;
        }} />
      </> : queue && (
        <div className="glass-card" style={{ overflowX: 'auto' }}>
          {queue.length === 0 ? <p className="text-muted" style={{ margin: 0 }}>Nothing is waiting.</p> : (
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
              <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
                <th style={cell}>Waiting</th><th style={cell}>Partner</th><th style={cell}>WAUID</th><th style={cell}>Document</th><th style={cell}>Client</th><th style={cell}>Reason</th><th />
              </tr></thead>
              <tbody>{queue.map((r) => (
                <tr key={r.id} style={{ borderTop: '1px solid var(--border-glass)' }}>
                  <td style={cell}>{waited(r.waiting_minutes)}</td><td style={cell}>{r.partner}{r.environment === 'UAT' && <span className="text-muted"> UAT</span>}</td>
                  <td style={{ ...cell, overflowWrap: 'anywhere' }}>{r.wauid}</td><td style={cell}>{r.business_type} › {r.document}</td><td style={cell}>{r.client_code}</td>
                  <td style={cell}>{r.reason ?? '—'}</td>
                  <td style={{ ...cell, textAlign: 'right' }}><button className="btn-primary" onClick={() => getReview(r.id).then(setOpen)
                    .catch(() => { setNotice({ text: 'This recheck is no longer waiting.', ok: false }); void load(); })}>Check</button></td>
                </tr>
              ))}</tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}
