/** Which fields one document returns, in what order, and which must be there. */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowDown, ArrowUp } from 'lucide-react';

import { copyMapping, getMapping, listPartnerDocuments, saveMapping, type MappableField, type Mapping, type PartnerDocument } from '../api/partnerSetup';
import { useRunner } from '../lib/useRunner';
import NoticeLine from './NoticeLine';

type Chosen = { code: string; mandatory: boolean };

function chosenOf(mapping: Mapping, type: MappableField['field_type']): Chosen[] {
  return mapping.fields.filter((f) => f.mapped && f.field_type === type)
    .sort((a, b) => (a.sequence ?? 0) - (b.sequence ?? 0)).map((f) => ({ code: f.code, mandatory: f.mandatory }));
}

function Section({ title, fields, chosen, onChange }: { title: string; fields: MappableField[]; chosen: Chosen[]; onChange: (c: Chosen[]) => void }) {
  const [query, setQuery] = useState('');
  const byCode = useMemo(() => new Map(fields.map((f) => [f.code, f])), [fields]);
  const used = new Set(chosen.map((c) => c.code));
  const rest = fields.filter((f) => !used.has(f.code) && `${f.name} ${f.api_name ?? ''} ${f.code}`.toLowerCase().includes(query.trim().toLowerCase()));
  const move = (i: number, by: number) => {
    const next = [...chosen];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    onChange(next);
  };
  return (
    <div className="glass-card" style={{ flex: '1 1 420px', minWidth: 0 }}>
      <h3>{title} <span className="text-muted">({chosen.length})</span></h3>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}><th>Use</th><th>Field</th><th>Mandatory</th><th>Order</th></tr></thead>
        <tbody>
          {chosen.map((c, i) => {
            const f = byCode.get(c.code);
            if (!f) return null;
            return (
              <tr key={c.code} style={{ borderTop: '1px solid var(--border-glass)' }}>
                <td style={{ padding: '6px 0' }}><input type="checkbox" checked aria-label={`Use ${f.name}`} onChange={() => onChange(chosen.filter((x) => x.code !== c.code))} /></td>
                <td>{f.name} <span className="text-muted">{f.api_name} · {f.number}</span></td>
                <td><input type="checkbox" checked={c.mandatory} aria-label={`${f.name} is mandatory`}
                  onChange={(e) => onChange(chosen.map((x) => (x.code === c.code ? { ...x, mandatory: e.target.checked } : x)))} /></td>
                <td style={{ whiteSpace: 'nowrap' }}>
                  <button type="button" className="btn-secondary" style={{ padding: 4 }} disabled={i === 0} aria-label={`Move ${f.name} up`} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
                  <button type="button" className="btn-secondary" style={{ padding: 4, marginLeft: 4 }} disabled={i === chosen.length - 1} aria-label={`Move ${f.name} down`} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
                </td>
              </tr>
            );
          })}
          {chosen.length === 0 && <tr><td colSpan={4} className="text-muted" style={{ padding: '8px 0' }}>None yet. Tick the fields to return below.</td></tr>}
        </tbody>
      </table>
      <input className="field-input" style={{ margin: '14px 0 8px' }} aria-label={`Find ${title.toLowerCase()}`} placeholder="Find a field to add" value={query} onChange={(e) => setQuery(e.target.value)} />
      <div style={{ maxHeight: 280, overflowY: 'auto', display: 'grid', gap: 4 }}>
        {rest.map((f) => (
          <label key={f.code} style={{ display: 'flex', gap: 8, fontSize: 14 }}>
            <input type="checkbox" checked={false} aria-label={`Use ${f.name}`} onChange={() => onChange([...chosen, { code: f.code, mandatory: false }])} />
            <span>{f.name} <span className="text-muted">{f.api_name}{f.partner_id ? ' · yours' : ''}</span></span>
          </label>
        ))}
      </div>
    </div>
  );
}

export default function FieldMapping() {
  const id = Number(useParams().documentId);
  const [mapping, setMapping] = useState<Mapping | null>(null);
  const [others, setOthers] = useState<PartnerDocument[]>([]);
  const [header, setHeader] = useState<Chosen[]>([]);
  const [detail, setDetail] = useState<Chosen[]>([]);
  const [from, setFrom] = useState('');

  const load = useCallback(async () => {
    const [m, docs] = await Promise.all([getMapping(id), listPartnerDocuments()]);
    setMapping(m);
    setHeader(chosenOf(m, 'header'));
    setDetail(chosenOf(m, 'detail'));
    setOthers(docs.filter((d) => d.id !== id && d.fields > 0));
  }, [id]);
  const { notice, setNotice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setNotice({ text: 'Could not load this document.', ok: false })); }, [load, setNotice]);

  if (!mapping) return <NoticeLine notice={notice} />;
  const doc = mapping.document;
  return (
    <div>
      <Link to="/partner/setup" className="text-muted">← Documents</Link>
      <h1>{doc.business_type} › {doc.name}</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        The API returns only the ticked fields, in this order. A mandatory field missing from a scan makes its result “recheck required”.
      </p>
      <NoticeLine notice={notice} />
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 16 }}>
        <button className="btn-primary" onClick={() => run(() => saveMapping(id, [...header, ...detail]), 'Mapping saved.')}>Save mapping</button>
        {others.length > 0 && <>
          <select className="field-input" style={{ width: 280 }} aria-label="Copy mapping from" value={from} onChange={(e) => setFrom(e.target.value)}>
            <option value="">Copy mapping from…</option>
            {others.map((d) => <option key={d.id} value={d.id}>{d.business_type} › {d.name}</option>)}
          </select>
          <button className="btn-secondary" disabled={!from} onClick={() => run(() => copyMapping(id, Number(from)), 'Mapping copied.')}>Copy</button>
        </>}
      </div>
      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
        <Section title="Header fields" fields={mapping.fields.filter((f) => f.field_type === 'header')} chosen={header} onChange={setHeader} />
        <Section title="Item fields" fields={mapping.fields.filter((f) => f.field_type === 'detail')} chosen={detail} onChange={setDetail} />
      </div>
    </div>
  );
}
