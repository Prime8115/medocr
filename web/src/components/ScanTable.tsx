import { Link } from 'react-router-dom';

import type { ScanLine, ScanStatus } from '../api/partnerDashboard';
import { waited } from '../api/scans';
import { colorOf, shortTime, STATUS } from '../lib/scanStatus';

const cell = { padding: '8px 8px', verticalAlign: 'top' as const };

export function StatusMark({ status }: { status: ScanStatus }) {
  return <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center', whiteSpace: 'nowrap' }}>
    <span aria-hidden style={{ width: 8, height: 8, borderRadius: 4, background: colorOf(status) }} />{STATUS[status].label}</span>;
}

/** Scans in rows, each opening its own page. */
export default function ScanTable({ scans, waiting = false, empty }: { scans: ScanLine[]; waiting?: boolean; empty: string }) {
  if (scans.length === 0) return <p className="text-muted">{empty}</p>;
  return (
    <div style={{ overflowX: 'auto' }}>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
          {waiting && <th style={cell}>Waiting</th>}<th style={cell}>WAUID</th><th style={cell}>Uploaded</th><th style={cell}>Document</th><th style={cell}>Software</th>
          <th style={cell}>Client</th><th style={cell}>User</th><th style={cell}>Pages</th><th style={cell}>Status</th><th style={cell}>Attempts</th><th style={cell}>Accuracy</th>
        </tr></thead>
        <tbody>{scans.map((s) => (
          <tr key={s.id} className="data-row" style={{ borderTop: '1px solid var(--border-glass)', cursor: 'default' }}>
            {waiting && <td style={{ ...cell, whiteSpace: 'nowrap' }}>{waited(s.waiting_minutes)}</td>}
            <td style={{ ...cell, minWidth: 200, overflowWrap: 'anywhere' }}><Link to={`/partner/scans/${s.id}`} style={{ color: '#a5b4fc' }}>{s.wauid}</Link>
              {s.reference_no && <div className="text-muted">{s.reference_no}</div>}</td>
            <td style={{ ...cell, whiteSpace: 'nowrap' }}>{shortTime(s.uploaded_at)}</td><td style={cell}>{s.business_type} · {s.document}</td>
            <td style={cell}>{s.software}</td><td style={cell} title={s.client ?? undefined}>{s.client_code}{s.branch && <span className="text-muted"> · {s.branch}</span>}</td>
            <td style={cell}>{s.user ?? '—'}</td><td style={cell}>{s.pages ?? '—'}</td><td style={cell}><StatusMark status={s.status} /></td>
            <td style={cell}>{s.attempts}</td><td style={cell}>{s.confidence === null ? '—' : `${Math.round(s.confidence)}%`}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
