/**
 * Field settings for one software (its defaults for every client) or for one
 * client of it (overrides on top of those defaults). Each field is enabled or
 * disabled, mandatory or optional; a client's field can go back to the
 * software default. Every change is kept in the history below.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import { SlidersHorizontal } from 'lucide-react';

import { reason } from '../api/org';
import {
  clientFieldHistory, getClientFields, getSoftwareFields, setClientFields, setSoftwareFields, settingLabel,
  softwareFieldHistory, type ClientFieldRow, type HistoryEntry, type SettingChange, type SoftwareFieldRow,
} from '../api/fields';

type Choice = 'default' | 'mandatory' | 'optional' | 'disabled';
type Row = SoftwareFieldRow | ClientFieldRow;

function choiceOf(s: { enabled: boolean | null; requirement: string | null } | null): Choice {
  if (!s || (s.enabled === null && s.requirement === null)) return 'default';
  if (s.enabled === false) return 'disabled';
  return s.requirement === 'mandatory' ? 'mandatory' : 'optional';
}

function change(code: string, choice: Choice): SettingChange {
  if (choice === 'default') return { code, reset: true };
  if (choice === 'disabled') return { code, enabled: false, requirement: null };
  return { code, enabled: true, requirement: choice };
}

export default function FieldSettings() {
  const { softwareId, orgId } = useParams();
  const isClient = Boolean(orgId);
  const [title, setTitle] = useState('');
  const [rows, setRows] = useState<Row[]>([]);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [kind, setKind] = useState<'header' | 'detail'>('header');
  const [query, setQuery] = useState('');

  const load = useCallback(async () => {
    if (!softwareId) return;
    if (orgId) {
      const out = await getClientFields(orgId, softwareId);
      setTitle(`${out.client.name} · ${out.software.name}`);
      setRows(out.fields);
      setHistory(await clientFieldHistory(orgId, softwareId));
    } else {
      const out = await getSoftwareFields(softwareId);
      setTitle(`${out.software.name} defaults`);
      setRows(out.fields);
      setHistory(await softwareFieldHistory(softwareId));
    }
  }, [orgId, softwareId]);

  useEffect(() => { load().catch((e) => setMessage({ text: reason(e, 'Could not load the field settings.'), ok: false })); }, [load]);

  async function save(row: Row, choice: Choice) {
    if (!softwareId) return;
    setMessage(null);
    try {
      const changes = [change(row.code, choice)];
      if (orgId) await setClientFields(orgId, softwareId, changes);
      else await setSoftwareFields(softwareId, changes);
      setMessage({ text: `${row.name}: ${choice === 'default' ? (isClient ? 'back to the software default' : 'back to the Field Master default') : settingLabel(choice === 'disabled' ? { enabled: false, requirement: null } : { enabled: true, requirement: choice })}.`, ok: true });
      await load();
    } catch (e) {
      setMessage({ text: reason(e, 'Could not save the setting.'), ok: false });
    }
  }

  const names = useMemo(() => new Map(rows.map((r) => [r.code, r.name])), [rows]);
  const shown = rows.filter((r) => r.field_type === kind && r.is_active
    && (!query.trim() || `${r.code} ${r.name}`.toLowerCase().includes(query.trim().toLowerCase())));
  const overridden = isClient ? rows.filter((r) => (r as ClientFieldRow).client).length : rows.filter((r) => (r as SoftwareFieldRow).software).length;

  return (
    <div>
      <div style={{ fontSize: 13, marginBottom: 6 }}><Link to="/partner">← Partner console</Link></div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><SlidersHorizontal size={24} /> {title || 'Field settings'}</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        {isClient
          ? 'This client follows the software defaults. Change a field to override it for this client only; later changes to the software default still reach every field not overridden.'
          : 'Defaults for every client using this software. A client that overrides a field keeps its own setting for it.'}
        {' '}Mandatory fields left empty keep a bill in review until they are filled in; disabled fields are left out of the API and of what is sent to the software.
      </p>
      {message && (
        <div role="status" style={{ marginBottom: 12, color: message.ok ? 'var(--success, #4ade80)' : 'var(--danger)' }}>{message.text}</div>
      )}

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12, alignItems: 'center' }}>
        {(['header', 'detail'] as const).map((k) => (
          <button key={k} className={kind === k ? 'btn-primary' : 'btn-secondary'} onClick={() => setKind(k)}>
            {k === 'header' ? 'Header' : 'Detail'} fields
          </button>
        ))}
        <input className="field-input" style={{ flex: '1 1 200px' }} aria-label="Find a field" placeholder="Find a field"
          value={query} onChange={(e) => setQuery(e.target.value)} />
        <span className="text-muted" style={{ fontSize: 13 }}>{overridden} field(s) set {isClient ? 'for this client' : 'for this software'}</span>
      </div>

      <div className="glass-card" style={{ padding: 0, overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
              <th style={{ padding: '8px 16px' }}>Field</th>
              <th>{isClient ? 'Software default' : 'Field Master default'}</th>
              <th>{isClient ? 'This client' : 'This software'}</th>
              <th>Result</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => {
              const base = isClient ? (r as ClientFieldRow).default : r.master;
              const own = isClient ? (r as ClientFieldRow).client : (r as SoftwareFieldRow).software;
              const current = choiceOf(own);
              return (
                <tr key={r.code} style={{ borderTop: '1px solid var(--border-glass)' }}>
                  <td style={{ padding: '8px 16px' }}>
                    {r.name} <code className="text-muted" style={{ fontSize: 12 }}>{r.code}</code>
                    {!r.is_builtin && <span className="badge badge-queued" style={{ marginLeft: 6 }}>custom</span>}
                  </td>
                  <td className="text-muted">{settingLabel(base)}</td>
                  <td>
                    <select className="field-input" style={{ width: 'auto' }} aria-label={`Setting of ${r.name}`} value={current}
                      onChange={(e) => save(r, e.target.value as Choice)}>
                      <option value="default">{isClient ? 'Use software default' : 'Use Field Master default'}</option>
                      <option value="mandatory">Enabled · Mandatory</option>
                      <option value="optional">Enabled · Optional</option>
                      <option value="disabled">Disabled</option>
                    </select>
                    {own && current !== 'default' && (
                      <button className="btn-secondary" style={{ marginLeft: 6 }} onClick={() => save(r, 'default')}>
                        Reset
                      </button>
                    )}
                  </td>
                  <td style={{ fontWeight: 600, color: !r.effective.enabled ? 'var(--text-muted, #94a3b8)' : undefined }}>
                    {settingLabel(r.effective)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="glass-card" style={{ marginTop: 16 }}>
        <h3 style={{ marginTop: 0 }}>History</h3>
        {history.length === 0 && <div className="text-muted" style={{ fontSize: 13 }}>No changes yet.</div>}
        {history.map((h, i) => (
          <div key={i} style={{ fontSize: 13, padding: '4px 0', borderTop: i ? '1px solid var(--border-glass)' : undefined }}>
            <span className="text-muted">{h.at ? new Date(h.at).toLocaleString() : ''}</span>{' '}
            <strong>{names.get(h.field_code) ?? h.field_code}</strong>:{' '}
            {settingLabel(h.before as never) || '—'} → {h.after ? settingLabel(h.after as never) : 'default'}
            {h.by && <span className="text-muted"> by {h.by}</span>}
          </div>
        ))}
      </div>
    </div>
  );
}
