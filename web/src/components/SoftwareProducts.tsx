/**
 * The partner's software products (PDISPLUS, Drugplus, MRBuddy...). Clients are
 * given the products they use; each product will carry default field settings.
 */
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Boxes, Plus } from 'lucide-react';

import { addSoftware, changeSoftware, type SoftwareProduct } from '../api/partner';
import { listBusinessTypes, type BusinessType } from '../api/partnerSetup';

export default function SoftwareProducts({ products, run }: {
  products: SoftwareProduct[];
  run: (action: () => Promise<unknown>, done: string) => Promise<boolean>;
}) {
  const [form, setForm] = useState({ code: '', name: '' });
  const [types, setTypes] = useState<BusinessType[]>([]);
  useEffect(() => { listBusinessTypes().then(setTypes).catch(() => setTypes([])); }, []);

  return (
    <div className="glass-card" style={{ marginBottom: 16 }}>
      <h3 style={{ marginTop: 0, display: 'flex', alignItems: 'center', gap: 8 }}><Boxes size={18} /> Software products</h3>
      <p className="text-muted" style={{ fontSize: 13, marginTop: 0 }}>
        Your products. Give each client the ones it uses, below. A code never changes once made; integrations use it.
      </p>
      {products.length > 0 && (
        <div style={{ overflowX: 'auto', marginBottom: 12 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
            <thead>
              <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
                <th style={{ padding: '6px 4px' }}>Code</th><th>Name</th>{types.length > 0 && <th>Business type</th>}<th>Clients</th><th />
              </tr>
            </thead>
            <tbody>
              {products.map((p) => (
                <tr key={p.id} style={{ borderTop: '1px solid var(--border-glass)', opacity: p.is_active ? 1 : 0.55 }}>
                  <td style={{ padding: '8px 4px' }}><code>{p.code}</code></td>
                  <td>
                    <input className="field-input" aria-label={`Name of ${p.code}`} defaultValue={p.name}
                      onBlur={(e) => {
                        const v = e.target.value.trim();
                        if (v && v !== p.name) run(() => changeSoftware(p.id, { name: v }), `${p.code} renamed.`);
                      }} />
                  </td>
                  {types.length > 0 && <td>
                    <select className="field-input" aria-label={`Business type of ${p.code}`} value={p.business_type_id ?? ''}
                      onChange={(e) => run(() => changeSoftware(p.id, { business_type_id: e.target.value ? Number(e.target.value) : null }), `${p.code} saved.`)}>
                      <option value="">None</option>
                      {types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                    </select>
                  </td>}
                  <td>{p.clients ?? 0}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <Link className="btn-secondary" style={{ marginRight: 6, textDecoration: 'none' }} to={`/partner/software/${p.id}/fields`}>Field settings</Link>
                    <button className="btn-secondary" onClick={() => run(() => changeSoftware(p.id, { is_active: !p.is_active }),
                      `${p.name} ${p.is_active ? 'switched off' : 'switched on'}.`)}>
                      {p.is_active ? 'Switch off' : 'Switch on'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }}
        onSubmit={async (e) => {
          e.preventDefault();
          if (await run(() => addSoftware({ code: form.code.trim(), name: form.name.trim() }), `${form.name.trim()} added.`)) {
            setForm({ code: '', name: '' });
          }
        }}>
        <label style={{ flex: '1 1 140px' }}>Code<input className="field-input" required placeholder="PDISPLUS" value={form.code}
          onChange={(e) => setForm({ ...form, code: e.target.value })} /></label>
        <label style={{ flex: '2 1 220px' }}>Name<input className="field-input" required placeholder="PDIS Plus" value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <button className="btn-secondary" type="submit"><Plus size={16} /> Add product</button>
      </form>
    </div>
  );
}
