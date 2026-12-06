import { useEffect, useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react';

import {
  errorDetail,
  getExtraColumns,
  updateConnector,
  type Connector,
  type ConnectorOptions,
  type ExportColumn,
  type ExtraColumn,
} from '../api/connectors';

const EXTRA = 'extra:';

/**
 * A connection's own column list: which fields its ERP receives, in which
 * order, under which headings. Starts from the connection's list, or from its
 * profile's. Saved lists are checked on the server (mapping.check_columns).
 */
export default function ColumnEditor({ c, options, onCancel, onSaved }: {
  c: Connector;
  options: ConnectorOptions | null;
  onCancel: () => void;
  onSaved: (text: string) => void;
}) {
  const own = Array.isArray(c.config.columns) ? (c.config.columns as ExportColumn[]) : null;
  const profile = String(c.config.profile ?? 'generic');
  const start = own ?? options?.profile_columns?.[profile] ?? options?.profile_columns?.generic ?? [];
  const [columns, setColumns] = useState<ExportColumn[]>(() => start.map((col) => ({ ...col })));
  const [extras, setExtras] = useState<ExtraColumn[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    getExtraColumns().then(setExtras).catch(() => setExtras([]));
  }, []);

  const fields = useMemo(() => options?.fields ?? [], [options]);
  const labelOf = useMemo(() => new Map(fields.map((f) => [f.key, f.label])), [fields]);
  // An extra column already in the list stays choosable even if no recent bill shows it.
  const extraFields = useMemo(() => {
    const seen = new Map(extras.map((e) => [e.field, e]));
    for (const col of columns) {
      if (col.field.startsWith(EXTRA) && !seen.has(col.field)) {
        seen.set(col.field, { label: col.field.slice(EXTRA.length), field: col.field, lines: 0 });
      }
    }
    return [...seen.values()];
  }, [extras, columns]);

  function change(i: number, patch: Partial<ExportColumn>) {
    setColumns((cols) => cols.map((col, n) => (n === i ? { ...col, ...patch } : col)));
  }

  function move(i: number, by: number) {
    setColumns((cols) => {
      const next = [...cols];
      const j = i + by;
      if (j < 0 || j >= next.length) return cols;
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  }

  function add() {
    const used = new Set(columns.map((col) => col.field));
    const first = fields.find((f) => !used.has(f.key)) ?? fields[0];
    if (first) setColumns((cols) => [...cols, { header: first.label, field: first.key }]);
  }

  async function save(list: ExportColumn[] | null, done: string) {
    setSaving(true);
    setError(null);
    try {
      await updateConnector(c.id, { config: { columns: list ?? [] } });
      onSaved(done);
    } catch (e) {
      setError(errorDetail(e, 'Could not save the columns.'));
    } finally {
      setSaving(false);
    }
  }

  const headerCount = columns.filter((col) => fields.find((f) => f.key === col.field)?.level === 'header').length;

  return (
    <div style={{ marginTop: 16, borderTop: '1px solid var(--border-glass)', paddingTop: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', marginBottom: 8 }}>
        <div>
          <strong>Columns this connection sends</strong>
          <div className="text-muted" style={{ fontSize: 13 }}>
            {columns.length} columns · {headerCount} header, {columns.length - headerCount} line.
            {own ? ' Its own list.' : ` Starting from the ${profile} profile.`} Header fields repeat on every line.
          </div>
        </div>
        <button className="btn-secondary" onClick={add} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Plus size={14} /> Add column
        </button>
      </div>

      <div style={{ display: 'grid', gap: 6 }}>
        {columns.map((col, i) => (
          <div key={i} style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1.2fr) auto auto auto', gap: 6, alignItems: 'center' }}>
            <input className="input-field" aria-label={`Heading of column ${i + 1}`} value={col.header}
              onChange={(e) => change(i, { header: e.target.value })} />
            <select className="input-field" aria-label={`Field of column ${i + 1}`} value={col.field}
              onChange={(e) => {
                const field = e.target.value;
                const was = labelOf.get(col.field) ?? col.field.replace(EXTRA, '');
                const label = labelOf.get(field) ?? field.replace(EXTRA, '');
                // A heading still equal to the old field's label follows the new field.
                change(i, col.header === was ? { field, header: label } : { field });
              }}>
              <optgroup label="Invoice header">
                {fields.filter((f) => f.level === 'header').map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
              </optgroup>
              <optgroup label="Each line">
                {fields.filter((f) => f.level === 'line').map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
              </optgroup>
              {extraFields.length > 0 && (
                <optgroup label="Printed columns without a name">
                  {extraFields.map((e) => (
                    <option key={e.field} value={e.field}>{e.label}{e.lines ? ` (on ${e.lines} lines)` : ''}</option>
                  ))}
                </optgroup>
              )}
            </select>
            <button className="btn-secondary" aria-label={`Move column ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)} style={{ padding: '6px 8px' }}><ArrowUp size={14} /></button>
            <button className="btn-secondary" aria-label={`Move column ${i + 1} down`} disabled={i === columns.length - 1} onClick={() => move(i, 1)} style={{ padding: '6px 8px' }}><ArrowDown size={14} /></button>
            <button className="btn-secondary" aria-label={`Remove column ${i + 1}`} onClick={() => setColumns((cols) => cols.filter((_, n) => n !== i))} style={{ padding: '6px 8px' }}><X size={14} /></button>
          </div>
        ))}
      </div>

      {error && <div role="alert" style={{ marginTop: 10, color: 'var(--danger)' }}>{error}</div>}
      <div style={{ display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
        <button className="btn-primary" disabled={saving || columns.length === 0} onClick={() => save(columns, 'Columns saved.')}>
          {saving ? 'Saving…' : 'Save columns'}
        </button>
        {own && (
          <button className="btn-secondary" disabled={saving} onClick={() => save(null, `Back to the ${profile} profile's columns.`)}>
            Use the profile's columns
          </button>
        )}
        <button className="btn-secondary" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
