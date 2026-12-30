/**
 * What a partner's software scans: its business types, the documents of each,
 * and a way on to the fields each document returns (docs/PARTNER_API.md).
 */
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { FileStack, Plus } from 'lucide-react';

import {
  addBusinessType, addPartnerDocument, changeBusinessType, changePartnerDocument, deleteBusinessType, deletePartnerDocument,
  listBusinessTypes, listPartnerDocuments, type BusinessType, type PartnerDocument,
} from '../api/partnerSetup';
import { useRunner } from '../lib/useRunner';
import NoticeLine from './NoticeLine';

const BLANK_DOC = { business_type_id: '', code: '', name: '', confidence_threshold: '85', max_rechecks: '3', issued_by_client: false };
const cell = { padding: '8px 8px' };

export default function PartnerSetup({ admin = true }: { admin?: boolean }) {
  const [types, setTypes] = useState<BusinessType[]>([]);
  const [documents, setDocuments] = useState<PartnerDocument[]>([]);
  const [shown, setShown] = useState('');
  const [type, setType] = useState({ code: '', name: '' });
  const [doc, setDoc] = useState(BLANK_DOC);

  const load = useCallback(async () => {
    const [t, d] = await Promise.all([listBusinessTypes(), listPartnerDocuments()]);
    setTypes(t);
    setDocuments(d);
  }, []);
  const { notice, setNotice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setNotice({ text: 'Could not load your setup.', ok: false })); }, [load, setNotice]);

  const rows = documents.filter((d) => !shown || String(d.business_type_id) === shown);

  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><FileStack size={24} /> Documents</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        Your business types, the documents each one scans, and the fields each document returns to your software.
        Codes never change once made: the API uses them.
      </p>
      <NoticeLine notice={notice} />
      <fieldset disabled={!admin} style={{ border: 'none', padding: 0, margin: 0, minWidth: 0 }}>

      <div className="glass-card" style={{ marginBottom: 16 }}>
        <h3>Business types</h3>
        {types.length > 0 && (
          <div style={{ overflowX: 'auto', marginBottom: 12 }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
              <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
                <th style={cell}>ID</th><th style={cell}>Name</th><th style={cell}>Code</th><th style={cell}>Documents</th><th style={cell}>Software</th><th style={cell}>Status</th><th />
              </tr></thead>
              <tbody>
                {types.map((t) => (
                  <tr key={t.id} style={{ borderTop: '1px solid var(--border-glass)' }}>
                    <td style={cell}>{t.id}</td>
                    <td style={cell}><input className="field-input" aria-label={`Name of ${t.code}`} defaultValue={t.name}
                      onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== t.name) void run(() => changeBusinessType(t.id, { name: v }), `${t.code} renamed.`); }} /></td>
                    <td style={cell}><code>{t.code}</code></td><td style={cell}>{t.documents}</td><td style={cell}>{t.software}</td>
                    <td style={cell}>{t.is_active ? 'Active' : 'Inactive'}</td>
                    <td style={{ ...cell, textAlign: 'right', whiteSpace: 'nowrap' }}>
                      <button className="btn-secondary" onClick={() => run(() => changeBusinessType(t.id, { is_active: !t.is_active }), `${t.name} ${t.is_active ? 'deactivated' : 'activated'}.`)}>
                        {t.is_active ? 'Deactivate' : 'Activate'}</button>
                      {t.documents + t.software === 0 && <button className="btn-secondary" style={{ marginLeft: 6 }}
                        onClick={() => run(() => deleteBusinessType(t.id), `${t.name} deleted.`)}>Delete</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {admin && <form style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }} onSubmit={async (e) => {
          e.preventDefault();
          if (await run(() => addBusinessType({ code: type.code.trim(), name: type.name.trim() }), `${type.name.trim()} added.`)) setType({ code: '', name: '' });
        }}>
          <label style={{ flex: '2 1 200px' }}>Business type<input className="field-input" required placeholder="Manufacturer" value={type.name}
            onChange={(e) => setType({ ...type, name: e.target.value })} /></label>
          <label style={{ flex: '1 1 120px' }}>Short code<input className="field-input" required maxLength={10} placeholder="MFR" value={type.code}
            onChange={(e) => setType({ ...type, code: e.target.value })} /></label>
          <button className="btn-secondary" type="submit"><Plus size={16} /> Add business type</button>
        </form>}
      </div>

      <div className="glass-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <h3>Documents</h3>
          <select className="field-input" style={{ width: 220 }} aria-label="Show documents of" value={shown} onChange={(e) => setShown(e.target.value)}>
            <option value="">All business types</option>
            {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </div>
        {rows.length === 0 ? <p className="text-muted">No documents yet.</p> : (
          <div style={{ overflowX: 'auto', marginBottom: 12 }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
              <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
                <th style={cell}>ID</th><th style={cell}>Business type</th><th style={cell}>Document</th><th style={cell}>Fields</th>
                <th style={cell}>Threshold %</th><th style={cell}>Rechecks</th><th style={cell}>Issued by</th><th />
              </tr></thead>
              <tbody>
                {rows.map((d) => (
                  <tr key={d.id} style={{ borderTop: '1px solid var(--border-glass)', opacity: d.is_active ? 1 : 0.55 }}>
                    <td style={cell}>{d.id}</td><td style={cell}>{d.business_type}</td>
                    <td style={cell}>{d.name}<div><code style={{ fontSize: 12 }}>{d.code}</code></div></td>
                    <td style={cell}>{d.fields ? `${d.fields} (${d.mandatory_fields} mandatory)` : 'Not mapped yet'}</td>
                    <td style={cell}><input className="field-input" style={{ width: 80 }} type="number" min={1} max={100} aria-label={`Threshold of ${d.name}`}
                      defaultValue={d.confidence_threshold} onBlur={(e) => { const v = Number(e.target.value); if (v && v !== d.confidence_threshold) void run(() => changePartnerDocument(d.id, { confidence_threshold: v }), `${d.name} threshold saved.`); }} /></td>
                    <td style={cell}><input className="field-input" style={{ width: 70 }} type="number" min={0} max={10} aria-label={`Rechecks of ${d.name}`}
                      defaultValue={d.max_rechecks} onBlur={(e) => { const v = Number(e.target.value); if (e.target.value !== '' && v !== d.max_rechecks) void run(() => changePartnerDocument(d.id, { max_rechecks: v }), `${d.name} recheck limit saved.`); }} /></td>
                    <td style={cell}><select className="field-input" aria-label={`Who issues ${d.name}`} value={d.issued_by_client ? 'client' : 'other'}
                      onChange={(e) => run(() => changePartnerDocument(d.id, { issued_by_client: e.target.value === 'client' }), `${d.name} saved.`)}>
                      <option value="other">Its supplier</option><option value="client">The client</option></select></td>
                    <td style={{ ...cell, textAlign: 'right', whiteSpace: 'nowrap' }}>
                      {admin && <Link className="btn-secondary" style={{ textDecoration: 'none' }} to={`/partner/documents/${d.id}/fields`}>Map fields</Link>}
                      <button className="btn-secondary" style={{ marginLeft: 6 }} onClick={() => run(() => changePartnerDocument(d.id, { is_active: !d.is_active }), `${d.name} ${d.is_active ? 'deactivated' : 'activated'}.`)}>
                        {d.is_active ? 'Deactivate' : 'Activate'}</button>
                      {!d.is_active && <button className="btn-secondary" style={{ marginLeft: 6 }} onClick={() => run(() => deletePartnerDocument(d.id), `${d.name} deleted.`)}>Delete</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {admin && <form style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 10, alignItems: 'end' }} onSubmit={async (e) => {
          e.preventDefault();
          const body = { business_type_id: Number(doc.business_type_id), code: doc.code.trim(), name: doc.name.trim(),
            confidence_threshold: Number(doc.confidence_threshold), max_rechecks: Number(doc.max_rechecks), issued_by_client: doc.issued_by_client };
          if (await run(() => addPartnerDocument(body), `${body.name} added. Now map its fields.`)) setDoc({ ...BLANK_DOC, business_type_id: doc.business_type_id });
        }}>
          <label>Business type<select className="field-input" required value={doc.business_type_id} onChange={(e) => setDoc({ ...doc, business_type_id: e.target.value })}>
            <option value="">Choose…</option>{types.filter((t) => t.is_active).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select></label>
          <label>Document name<input className="field-input" required placeholder="PurchaseInvoice" value={doc.name} onChange={(e) => setDoc({ ...doc, name: e.target.value })} /></label>
          <label>Document code<input className="field-input" required placeholder="PURCH_INV" value={doc.code} onChange={(e) => setDoc({ ...doc, code: e.target.value })} /></label>
          <label>Confidence threshold %<input className="field-input" type="number" min={1} max={100} value={doc.confidence_threshold} onChange={(e) => setDoc({ ...doc, confidence_threshold: e.target.value })} /></label>
          <label>Rechecks allowed<input className="field-input" type="number" min={0} max={10} value={doc.max_rechecks} onChange={(e) => setDoc({ ...doc, max_rechecks: e.target.value })} /></label>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}><input type="checkbox" checked={doc.issued_by_client} onChange={(e) => setDoc({ ...doc, issued_by_client: e.target.checked })} /> The client issues it (a sales invoice)</label>
          <div><button className="btn-primary" type="submit"><Plus size={16} /> Add document</button></div>
        </form>}
      </div>
      </fieldset>
    </div>
  );
}
