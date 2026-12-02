import { useMemo, useState } from 'react';

import type { DailyPoint, Stats } from '../api/analytics';
import { PERIODS, compact, minutes, num, pct, readerLabel, when } from '../lib/analyticsFormat';

export function PeriodPicker({ days, onChange }: { days: number; onChange: (d: number) => void }) {
  return (
    <div role="group" aria-label="Period" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
      {PERIODS.map((d) => (
        <button key={d} type="button" className={d === days ? 'btn-primary' : 'btn-secondary'}
          aria-pressed={d === days} onClick={() => onChange(d)} style={{ padding: '6px 12px' }}>
          {d === 365 ? '1 year' : `${d} days`}
        </button>
      ))}
    </div>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="glass-card" style={{ padding: 16, margin: 0 }}>
      <div className="text-muted" style={{ fontSize: 12, textTransform: 'uppercase', letterSpacing: 0.4 }}>{label}</div>
      <div style={{ fontSize: 26, fontWeight: 700, marginTop: 4, fontVariantNumeric: 'tabular-nums' }}>{value}</div>
      {sub && <div className="text-muted" style={{ fontSize: 12, marginTop: 2 }}>{sub}</div>}
    </div>
  );
}

export function StatTiles({ s }: { s: Stats }) {
  const delivered = s.deliveries.imported + s.deliveries.received + s.deliveries.file_written;
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: 12, marginBottom: 20 }}>
      <Tile label="Documents" value={num(s.documents)} sub={`${num(s.pages)} pages · ${num(s.line_items)} lines`} />
      <Tile label="Verified on arrival" value={pct(s.verified_rate)} sub={`${num(s.verified_on_arrival)} of ${num(s.read)} read`} />
      <Tile label="Approved" value={pct(s.approval_rate)} sub={`${num(s.approved)} documents`} />
      <Tile label="Corrections" value={num(s.corrections)} sub={`on ${num(s.corrected_documents)} documents`} />
      <Tile label="Sent to ERP" value={num(delivered)} sub={`${num(s.deliveries.imported)} imported · ${num(s.deliveries.failed)} failed`} />
      <Tile label="Failed reads" value={num(s.failed)} sub={`${num(s.reports)} problem reports`} />
      <Tile label="Upload to approval" value={minutes(s.turnaround_minutes_median)} sub="median" />
      <Tile label="Active users" value={num(s.active_users)} sub={`last activity ${when(s.last_activity)}`} />
      <Tile label="AI usage" value={compact(s.ai.tokens)} sub={`tokens · ${num(s.ai.calls)} calls on ${num(s.ai.documents)} docs`} />
      <Tile label="Free reader share" value={pct(s.free_reader_share)} sub="read without AI" />
    </div>
  );
}

/** Uploads per day, one series; hover a day for its approvals and failures. */
export function DailyChart({ daily }: { daily: DailyPoint[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const max = Math.max(1, ...daily.map((d) => d.uploaded));
  const W = 720, H = 160, pad = 24;
  const step = (W - pad) / Math.max(1, daily.length);
  const bar = Math.max(1, Math.min(18, step - 2));
  const point = hover != null ? daily[hover] : null;
  if (!daily.length) return null;
  return (
    <div className="glass-card" style={{ marginBottom: 20 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 8, gap: 8, flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0 }}>Documents uploaded per day</h3>
        <button type="button" className="btn-secondary" style={{ padding: '4px 10px', fontSize: 12 }} onClick={() => setAsTable((v) => !v)}>
          {asTable ? 'Show chart' : 'Show table'}
        </button>
      </div>
      {asTable ? (
        <div style={{ maxHeight: 260, overflowY: 'auto' }}>
          <table style={{ width: '100%', fontSize: 13, borderCollapse: 'collapse' }}>
            <thead><tr className="text-muted" style={{ textAlign: 'right' }}><th style={{ textAlign: 'left' }}>Day</th><th>Uploaded</th><th>Approved</th><th>Failed</th></tr></thead>
            <tbody>
              {daily.map((d) => (
                <tr key={d.date} style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                  <td style={{ textAlign: 'left' }}>{d.date}</td><td>{d.uploaded}</td><td>{d.approved}</td><td>{d.failed}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div style={{ position: 'relative' }}>
          <svg viewBox={`0 0 ${W} ${H + 18}`} width="100%" role="img"
            aria-label={`Uploads per day from ${daily[0].date} to ${daily[daily.length - 1].date}, peak ${max}`}
            onMouseLeave={() => setHover(null)}>
            <line x1={pad} x2={W} y1={H} y2={H} stroke="var(--border-glass)" strokeWidth={1} />
            <text x={pad - 4} y={10} fill="var(--text-secondary)" fontSize={10} textAnchor="end">{max}</text>
            <text x={pad - 4} y={H} fill="var(--text-secondary)" fontSize={10} textAnchor="end">0</text>
            {daily.map((d, i) => {
              const h = (d.uploaded / max) * (H - 12);
              const x = pad + i * step + (step - bar) / 2;
              return (
                <g key={d.date} onMouseEnter={() => setHover(i)}>
                  <rect x={pad + i * step} y={0} width={step} height={H} fill="transparent" />
                  {d.uploaded > 0 && (
                    <rect x={x} y={H - h} width={bar} height={h} rx={Math.min(4, bar / 2)}
                      fill="var(--primary-color)" opacity={hover == null || hover === i ? 1 : 0.45} />
                  )}
                </g>
              );
            })}
            <text x={pad} y={H + 14} fill="var(--text-secondary)" fontSize={10}>{daily[0].date}</text>
            <text x={W} y={H + 14} fill="var(--text-secondary)" fontSize={10} textAnchor="end">{daily[daily.length - 1].date}</text>
          </svg>
          {point && (
            <div role="tooltip" style={{
              position: 'absolute', top: 0, left: `${Math.min(80, ((pad + hover! * step) / W) * 100)}%`,
              background: 'rgba(15, 23, 42, 0.95)', border: '1px solid var(--border-glass)', borderRadius: 8,
              padding: '6px 10px', fontSize: 12, pointerEvents: 'none', whiteSpace: 'nowrap',
            }}>
              <div style={{ fontWeight: 600 }}>{point.date}</div>
              <div>{point.uploaded} uploaded</div>
              <div className="text-muted">{point.approved} approved · {point.failed} failed</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function ReaderSplit({ s }: { s: Stats }) {
  const total = Object.values(s.by_reader).reduce((a, b) => a + b, 0);
  const statuses = Object.entries(s.by_status).sort((a, b) => b[1] - a[1]);
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12, marginBottom: 20 }}>
      <div className="glass-card" style={{ margin: 0 }}>
        <h3 style={{ marginTop: 0 }}>How documents were read</h3>
        {total === 0 ? <div className="text-muted">No documents read in this period.</div> : (
          Object.entries(s.by_reader).sort((a, b) => b[1] - a[1]).map(([k, n]) => (
            <div key={k} style={{ marginBottom: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                <span>{readerLabel(k)}</span><span style={{ fontVariantNumeric: 'tabular-nums' }}>{num(n)} · {pct(n / total)}</span>
              </div>
              <div style={{ height: 6, background: 'var(--border-glass)', borderRadius: 3, marginTop: 4 }}>
                <div style={{ width: `${(n / total) * 100}%`, height: 6, background: 'var(--primary-color)', borderRadius: 3 }} />
              </div>
            </div>
          ))
        )}
      </div>
      <div className="glass-card" style={{ margin: 0 }}>
        <h3 style={{ marginTop: 0 }}>Where documents are now</h3>
        {statuses.length === 0 ? <div className="text-muted">No documents in this period.</div> : (
          <table style={{ width: '100%', fontSize: 13 }}>
            <tbody>
              {statuses.map(([k, n]) => (
                <tr key={k}><td style={{ textTransform: 'capitalize' }}>{k.replace(/_/g, ' ')}</td>
                  <td style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{num(n)}</td></tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

export interface Row { id: string; name: string; sub?: string; stats: Stats }

type SortKey = 'name' | 'documents' | 'verified_rate' | 'approval_rate' | 'corrections' | 'sent' | 'failed' | 'tokens' | 'active_users' | 'last_activity';

const COLUMNS: { key: SortKey; label: string; value: (r: Row) => number | string; show: (r: Row) => string }[] = [
  { key: 'documents', label: 'Documents', value: (r) => r.stats.documents, show: (r) => num(r.stats.documents) },
  { key: 'verified_rate', label: 'Verified', value: (r) => r.stats.verified_rate ?? -1, show: (r) => pct(r.stats.verified_rate) },
  { key: 'approval_rate', label: 'Approved', value: (r) => r.stats.approval_rate ?? -1, show: (r) => pct(r.stats.approval_rate) },
  { key: 'corrections', label: 'Corrections', value: (r) => r.stats.corrections, show: (r) => num(r.stats.corrections) },
  { key: 'sent', label: 'Sent to ERP', value: (r) => r.stats.deliveries.total - r.stats.deliveries.failed, show: (r) => num(r.stats.deliveries.total - r.stats.deliveries.failed) },
  { key: 'failed', label: 'Failed', value: (r) => r.stats.failed, show: (r) => num(r.stats.failed) },
  { key: 'tokens', label: 'AI tokens', value: (r) => r.stats.ai.tokens, show: (r) => compact(r.stats.ai.tokens) },
  { key: 'active_users', label: 'Users', value: (r) => r.stats.active_users, show: (r) => num(r.stats.active_users) },
  { key: 'last_activity', label: 'Last activity', value: (r) => r.stats.last_activity ?? '', show: (r) => when(r.stats.last_activity) },
];

export function Breakdown({ title, rows, onSelect, nameLabel }: {
  title: string; rows: Row[]; onSelect?: (r: Row) => void; nameLabel: string;
}) {
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: 'documents', desc: true });
  const sorted = useMemo(() => {
    const col = COLUMNS.find((c) => c.key === sort.key);
    const value = (r: Row) => (sort.key === 'name' ? r.name.toLowerCase() : col!.value(r));
    return [...rows].sort((a, b) => {
      const x = value(a), y = value(b);
      const c = x < y ? -1 : x > y ? 1 : 0;
      return sort.desc ? -c : c;
    });
  }, [rows, sort]);
  const head = (key: SortKey, label: string, left = false) => (
    <th key={key} style={{ padding: left ? '8px 20px' : '8px 10px', textAlign: left ? 'left' : 'right', whiteSpace: 'nowrap' }}
      aria-sort={sort.key === key ? (sort.desc ? 'descending' : 'ascending') : 'none'}>
      <button type="button" onClick={() => setSort((s) => ({ key, desc: s.key === key ? !s.desc : key !== 'name' }))}
        style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', font: 'inherit', textTransform: 'inherit', padding: 0 }}>
        {label}{sort.key === key ? (sort.desc ? ' ↓' : ' ↑') : ''}
      </button>
    </th>
  );
  return (
    <div className="glass-card" style={{ padding: 0, overflowX: 'auto', marginBottom: 20 }}>
      <h3 style={{ padding: '16px 20px 0', margin: 0 }}>{title}</h3>
      {rows.length === 0 ? <div className="text-muted" style={{ padding: 20 }}>Nothing to show.</div> : (
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14, marginTop: 8 }}>
          <thead>
            <tr className="text-muted" style={{ fontSize: 12, textTransform: 'uppercase' }}>
              {head('name', nameLabel, true)}
              {COLUMNS.map((c) => head(c.key, c.label))}
            </tr>
          </thead>
          <tbody>
            {sorted.map((r) => (
              <tr key={r.id} onClick={onSelect ? () => onSelect(r) : undefined}
                style={{ borderTop: '1px solid var(--border-glass)', cursor: onSelect ? 'pointer' : 'default' }}>
                <td style={{ padding: '10px 20px' }}>
                  {onSelect ? (
                    <button type="button" onClick={(e) => { e.stopPropagation(); onSelect(r); }}
                      style={{ background: 'none', border: 'none', color: 'var(--primary-color)', cursor: 'pointer', font: 'inherit', padding: 0, textAlign: 'left' }}>
                      {r.name}
                    </button>
                  ) : r.name}
                  {r.sub && <div className="text-muted" style={{ fontSize: 12 }}>{r.sub}</div>}
                </td>
                {COLUMNS.map((c) => (
                  <td key={c.key} style={{ padding: '10px', textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{c.show(r)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
