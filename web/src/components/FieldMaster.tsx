/**
 * The Field Master: every field a bill's reading can give. Built-in fields are
 * what MediScan reads; custom fields are added here, with the words suppliers
 * print for them, and become available to every software's field settings at
 * once - no code change. MediScan's admin keeps everyone's fields; a partner
 * adds its own.
 */
import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { ListChecks, Plus } from 'lucide-react';

import { reason } from '../api/org';
import FieldTraining from './FieldTraining';
import { listPartnerDocuments, type PartnerDocument } from '../api/partnerSetup';
import { addField, changeField, listFields, type FieldDef, type FieldInput, type FieldScope } from '../api/fields';

const BLANK = { code: '', name: '', field_type: 'header', data_type: 'string', description: '', aliases: '', default_requirement: 'optional', api_name: '', validation_rule: '' };
const splitList = (text: string) => text.split(',').map((s) => s.trim()).filter(Boolean);

function FieldEditor({ field, editable, onSave }: { field: FieldDef; editable: boolean; onSave: (body: FieldInput) => Promise<boolean> }) {
  const [form, setForm] = useState({
    name: field.name, description: field.description ?? '', aliases: field.aliases.join(', '),
    sample_values: field.sample_values.join(', '), default_requirement: field.default_requirement,
    api_name: field.is_builtin ? '' : field.api_name ?? '', validation_rule: field.validation_rule ?? '',
  });
  return (
    <form style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10, padding: '8px 0 14px' }}
      onSubmit={async (e) => {
        e.preventDefault();
        await onSave({ name: form.name.trim(), description: form.description.trim() || null, aliases: splitList(form.aliases),
          sample_values: splitList(form.sample_values), default_requirement: form.default_requirement,
          ...(field.is_builtin ? {} : { api_name: form.api_name.trim() || null, validation_rule: form.validation_rule.trim() || null }) });
      }}>
      <label>Display name<input className="field-input" disabled={!editable} value={form.name}
        onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
      <label>Default type<select className="field-input" disabled={!editable} value={form.default_requirement}
        onChange={(e) => setForm({ ...form, default_requirement: e.target.value as FieldDef['default_requirement'] })}>
        <option value="optional">Optional</option><option value="mandatory">Mandatory</option>
      </select></label>
      <label style={{ gridColumn: '1 / -1' }}>Aliases - how bills print it, separated by commas<input className="field-input" disabled={!editable}
        value={form.aliases} placeholder="PO No., P.O. Number, Order Ref." onChange={(e) => setForm({ ...form, aliases: e.target.value })} /></label>
      <label style={{ gridColumn: '1 / -1' }}>Description<input className="field-input" disabled={!editable} value={form.description}
        onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
      <label style={{ gridColumn: '1 / -1' }}>Sample values, separated by commas<input className="field-input" disabled={!editable}
        value={form.sample_values} placeholder="PO-2026-1052" onChange={(e) => setForm({ ...form, sample_values: e.target.value })} /></label>
      {!field.is_builtin && <>
        <label>Name in the API<input className="field-input" disabled={!editable} value={form.api_name}
          onChange={(e) => setForm({ ...form, api_name: e.target.value })} /></label>
        <label>Format rule (a regular expression)<input className="field-input" disabled={!editable} value={form.validation_rule}
          placeholder="^[A-Z]{2}-[A-Z]{3}-\d{4,8}$" onChange={(e) => setForm({ ...form, validation_rule: e.target.value })} /></label>
      </>}
      {editable && <div><button className="btn-primary" type="submit">Save {field.name}</button></div>}
    </form>
  );
}

export default function FieldMaster({ scope }: { scope: FieldScope }) {
  const [fields, setFields] = useState<FieldDef[]>([]);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [form, setForm] = useState(BLANK);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [kind, setKind] = useState<'header' | 'detail'>('header');
  const [query, setQuery] = useState('');
  const [documents, setDocuments] = useState<PartnerDocument[]>([]);
  const [mapTo, setMapTo] = useState<number[]>([]);
  useEffect(() => { if (scope === 'partner') listPartnerDocuments().then(setDocuments).catch(() => setDocuments([])); }, [scope]);

  const load = useCallback(async () => setFields(await listFields(scope)), [scope]);
  useEffect(() => { load().catch((e) => setMessage({ text: reason(e, 'Could not load the fields.'), ok: false })); }, [load]);

  async function run(action: () => Promise<unknown>, done: string) {
    setMessage(null);
    try {
      await action();
      setMessage({ text: done, ok: true });
      await load();
      return true;
    } catch (e) {
      setMessage({ text: reason(e, 'That did not work. Please try again.'), ok: false });
      return false;
    }
  }

  // MediScan's admin edits everyone's fields; a partner only its own.
  const editable = (f: FieldDef) => (scope === 'platform' ? !f.partner_id : Boolean(f.partner_id));
  const shown = useMemo(() => fields.filter((f) => f.field_type === kind
    && (!query.trim() || `${f.code} ${f.name} ${f.aliases.join(' ')}`.toLowerCase().includes(query.trim().toLowerCase()))), [fields, kind, query]);
  const counts = { header: fields.filter((f) => f.field_type === 'header').length, detail: fields.filter((f) => f.field_type === 'detail').length };

  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><ListChecks size={24} /> Field Master</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        Every field a bill's reading can give. Each software then sets which are enabled and which are mandatory, and
        each client can change that for itself. {scope === 'partner' ? 'Fields you add here are for your software and clients only.' : ''}
      </p>
      {message && (
        <div role="status" style={{ marginBottom: 12, color: message.ok ? 'var(--success, #4ade80)' : 'var(--danger)' }}>{message.text}</div>
      )}

      <div className="glass-card" style={{ marginBottom: 16 }}>
        <button className="btn-primary" onClick={() => setAdding((v) => !v)}><Plus size={16} /> Add field</button>
        {adding && (
          <form style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, marginTop: 12 }}
            onSubmit={async (e) => {
              e.preventDefault();
              const body: FieldInput = {
                code: form.code.trim(), name: form.name.trim(), field_type: form.field_type as FieldDef['field_type'],
                data_type: form.data_type as FieldDef['data_type'], description: form.description.trim() || null,
                aliases: splitList(form.aliases), default_requirement: form.default_requirement as FieldDef['default_requirement'],
                ...(form.api_name.trim() ? { api_name: form.api_name.trim() } : {}),
                ...(form.validation_rule.trim() ? { validation_rule: form.validation_rule.trim() } : {}),
                ...(mapTo.length ? { map_to: mapTo } : {}),
              };
              if (await run(() => addField(scope, body), `${body.name} added. Enable it for a software to start using it.`)) {
                setForm(BLANK);
                setMapTo([]);
                setAdding(false);
                setKind(body.field_type ?? 'header');
              }
            }}>
            <label>Field code<input className="field-input" required placeholder="purchase_order_number" value={form.code}
              onChange={(e) => setForm({ ...form, code: e.target.value })} /></label>
            <label>Display name<input className="field-input" required placeholder="Purchase Order Number" value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label>Field type<select className="field-input" value={form.field_type} onChange={(e) => setForm({ ...form, field_type: e.target.value })}>
              <option value="header">Header (once per bill)</option><option value="detail">Detail (each line)</option>
            </select></label>
            <label>Data type<select className="field-input" value={form.data_type} onChange={(e) => setForm({ ...form, data_type: e.target.value })}>
              {['string', 'number', 'decimal', 'date', 'boolean'].map((t) => <option key={t} value={t}>{t[0].toUpperCase() + t.slice(1)}</option>)}
            </select></label>
            <label>Default type<select className="field-input" value={form.default_requirement}
              onChange={(e) => setForm({ ...form, default_requirement: e.target.value })}>
              <option value="optional">Optional</option><option value="mandatory">Mandatory</option>
            </select></label>
            <label style={{ gridColumn: '1 / -1' }}>Aliases - how bills print it, separated by commas<input className="field-input"
              placeholder="PO No., P.O. Number, Order Ref." value={form.aliases} onChange={(e) => setForm({ ...form, aliases: e.target.value })} /></label>
            <label style={{ gridColumn: '1 / -1' }}>Description or hint<input className="field-input" placeholder={'Printed under the supplier address, label "D.L. No."'}
              value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <label>Name in the API (optional)<input className="field-input" placeholder="DrugLicenceNo" value={form.api_name}
              onChange={(e) => setForm({ ...form, api_name: e.target.value })} /></label>
            <label>Format rule (optional)<input className="field-input" placeholder="^[A-Z]{2}-[A-Z]{3}-\d{4,8}$" value={form.validation_rule}
              onChange={(e) => setForm({ ...form, validation_rule: e.target.value })} /></label>
            {documents.length > 0 && (
              <fieldset style={{ gridColumn: '1 / -1', border: 'none', padding: 0, margin: 0 }}>
                <legend>Also map to</legend>
                <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap' }}>
                  {documents.filter((d) => d.is_active).map((d) => (
                    <label key={d.id}><input type="checkbox" checked={mapTo.includes(d.id)}
                      onChange={(e) => setMapTo(e.target.checked ? [...mapTo, d.id] : mapTo.filter((x) => x !== d.id))} /> {d.business_type_code} · {d.name}</label>
                  ))}
                </div>
              </fieldset>
            )}
            <div><button className="btn-primary" type="submit">Save field</button></div>
          </form>
        )}
      </div>

      {scope === 'partner' && <FieldTraining fields={fields} />}

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
        {(['header', 'detail'] as const).map((k) => (
          <button key={k} className={kind === k ? 'btn-primary' : 'btn-secondary'} onClick={() => setKind(k)}>
            {k === 'header' ? 'Header' : 'Detail'} fields ({counts[k]})
          </button>
        ))}
        <input className="field-input" style={{ flex: '1 1 200px' }} aria-label="Find a field" placeholder="Find a field"
          value={query} onChange={(e) => setQuery(e.target.value)} />
      </div>

      <div className="glass-card" style={{ padding: 0, overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
              <th style={{ padding: '8px 16px' }}>Field</th><th>Code</th><th>Data type</th><th>Aliases</th><th>Default</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((f) => (
              <Fragment key={f.id}>
                <tr style={{ borderTop: '1px solid var(--border-glass)', opacity: f.is_active ? 1 : 0.55 }}>
                  <td style={{ padding: '8px 16px' }}>
                    <button style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', padding: 0, font: 'inherit', textAlign: 'left' }}
                      aria-expanded={open === f.id} onClick={() => setOpen(open === f.id ? null : f.id)}>{f.name}</button>
                    <div className="text-muted" style={{ fontSize: 12 }}>{f.is_builtin ? 'Read by MediScan' : f.partner_id ? 'Your field' : 'Custom'}</div>
                  </td>
                  <td><code style={{ fontSize: 12 }}>{f.code}</code></td>
                  <td>{f.data_type}</td>
                  <td style={{ fontSize: 13, maxWidth: 280 }}>{f.aliases.join(', ') || <span className="text-muted">—</span>}</td>
                  <td>{f.default_requirement === 'mandatory' ? 'Mandatory' : 'Optional'}</td>
                  <td>
                    {editable(f) ? (
                      <button className="btn-secondary" onClick={() => run(() => changeField(scope, f.id, { is_active: !f.is_active }),
                        `${f.name} ${f.is_active ? 'switched off everywhere' : 'switched on'}.`)}>
                        {f.is_active ? 'Active' : 'Inactive'}
                      </button>
                    ) : (f.is_active ? 'Active' : 'Inactive')}
                  </td>
                </tr>
                {open === f.id && (
                  <tr><td colSpan={6} style={{ padding: '0 16px' }}>
                    <FieldEditor field={f} editable={editable(f)} onSave={(body) => run(() => changeField(scope, f.id, body), `${f.name} saved.`)} />
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
