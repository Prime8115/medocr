import { useMemo, useState } from 'react';

import type { DayCount } from '../api/partnerDashboard';
import { GROUPS } from '../lib/scanStatus';

const W = 760, H = 180, LEFT = 40, BOTTOM = 22, GAP = 2;

/** A clean number at or above the tallest bar. */
function ceiling(n: number): number {
  const step = 10 ** Math.floor(Math.log10(Math.max(1, n)));
  return [1, 2, 5, 10].map((m) => m * step).find((v) => v >= n) ?? n;
}
/** Weeks, when there are too many days for a bar each. */
function group(days: DayCount[]): DayCount[] {
  if (days.length <= 62) return days;
  const out: DayCount[] = [];
  days.forEach((d, i) => {
    if (i % 7 === 0) out.push({ ...d });
    else (['uploaded', 'success', 'recheck', 'processing', 'failed'] as const).forEach((k) => { out[out.length - 1][k] += d[k]; });
  });
  return out;
}
const day = (date: string) => new Date(`${date}T00:00:00`).toLocaleDateString([], { day: 'numeric', month: 'short' });

/** Uploads in time by what became of them: stacked bars, with a table beside. */
export default function ScanChart({ daily }: { daily: DayCount[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const bars = useMemo(() => group(daily), [daily]);
  const weekly = bars.length !== daily.length;
  const top = ceiling(Math.max(1, ...bars.map((b) => b.uploaded)));
  const step = (W - LEFT) / Math.max(1, bars.length);
  const width = Math.min(24, Math.max(2, step - 4));
  const shown = GROUPS.filter((g) => bars.some((b) => b[g.key] > 0) || g.key !== 'processing');
  const every = Math.ceil(bars.length / 10);
  const at = hover === null ? null : bars[hover];
  const title = weekly ? 'Uploads by week' : 'Uploads by day';

  return (
    <div className="glass-card" style={{ marginBottom: 16, minWidth: 0 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
        <h3 style={{ margin: 0 }}>{title}</h3>
        <div style={{ display: 'flex', gap: 14, alignItems: 'center', fontSize: 13 }}>
          {shown.map((g) => <span key={g.key} style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <span aria-hidden style={{ width: 10, height: 10, borderRadius: 2, background: g.color }} />{g.label}</span>)}
          <button type="button" className="btn-secondary" style={{ padding: '4px 10px', fontSize: 12 }} onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show table'}</button>
        </div>
      </div>
      {table ? (
        <div style={{ maxHeight: 260, overflowY: 'auto', marginTop: 10 }}>
          <table style={{ width: '100%', fontSize: 13, borderCollapse: 'collapse', fontVariantNumeric: 'tabular-nums' }}>
            <thead><tr className="text-muted" style={{ textAlign: 'right' }}><th style={{ textAlign: 'left' }}>{weekly ? 'Week from' : 'Day'}</th><th>Uploaded</th>{shown.map((g) => <th key={g.key}>{g.label}</th>)}</tr></thead>
            <tbody>{bars.map((b) => <tr key={b.date} style={{ textAlign: 'right' }}><td style={{ textAlign: 'left' }}>{day(b.date)}</td><td>{b.uploaded}</td>{shown.map((g) => <td key={g.key}>{b[g.key]}</td>)}</tr>)}</tbody>
          </table>
        </div>
      ) : (
        <div style={{ position: 'relative', marginTop: 10 }} onMouseLeave={() => setHover(null)}>
          <svg viewBox={`0 0 ${W} ${H + BOTTOM}`} width="100%" role="img" aria-label={`${title}, by status`}>
            {[0, 0.5, 1].filter((s) => Number.isInteger(top * s)).map((s) => <g key={s}>
              <line x1={LEFT} x2={W} y1={H - s * (H - 10)} y2={H - s * (H - 10)} stroke={s ? '#303030' : '#474747'} strokeWidth={1} />
              <text x={LEFT - 8} y={H - s * (H - 10) + 4} textAnchor="end" fontSize={11} fill="#94a3b8">{(top * s).toLocaleString()}</text>
            </g>)}
            {bars.map((b, i) => {
              const x = LEFT + i * step + (step - width) / 2;
              const parts = shown.filter((g) => b[g.key] > 0);
              let y = H;
              return (
                <g key={b.date} opacity={hover === null || hover === i ? 1 : 0.55}>
                  {parts.map((g, n) => {
                    const h = Math.max(2, (b[g.key] / top) * (H - 10) - (n ? GAP : 0));
                    y -= h + (n ? GAP : 0);
                    const r = n === parts.length - 1 ? Math.min(4, h, width / 2) : 0;
                    return <path key={g.key} fill={g.color} d={`M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + r}V${y + h}Z`} />;
                  })}
                  {i % every === 0 && <text x={x + width / 2} y={H + 16} textAnchor="middle" fontSize={11} fill="#94a3b8">{day(b.date)}</text>}
                  <rect data-testid="bar" x={LEFT + i * step} y={0} width={step} height={H} fill="transparent" onMouseEnter={() => setHover(i)} />
                </g>
              );
            })}
          </svg>
          {at && hover !== null && <div role="status" style={{ position: 'absolute', top: 0, pointerEvents: 'none', background: '#1e2430', border: '1px solid var(--border-glass)',
            borderRadius: 8, padding: '8px 12px', fontSize: 13, whiteSpace: 'nowrap',
            ...(hover < bars.length / 2 ? { left: `${((LEFT + (hover + 1) * step) / W) * 100}%` } : { right: `${(1 - (LEFT + hover * step) / W) * 100}%` }) }}>
            <strong>{weekly ? 'Week from ' : ''}{day(at.date)}: {at.uploaded}</strong>
            {shown.map((g) => <div key={g.key} style={{ display: 'flex', gap: 6, alignItems: 'center' }}><span style={{ width: 8, height: 8, borderRadius: 2, background: g.color }} />{g.label} {at[g.key]}</div>)}
          </div>}
        </div>
      )}
    </div>
  );
}
