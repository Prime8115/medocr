/**
 * The organisation's companies, the locations (workspaces) under each, and each
 * location's customers (docs/HIERARCHY.md). Admins change them; members see them.
 */
import { useCallback, useEffect, useState } from 'react';
import { Building, Plus, Users } from 'lucide-react';

import {
  addCompany, addCustomer, changeCompany, changeCustomer, listCompanies, listCustomers, moveWorkspace, reason,
  type Company, type Customer,
} from '../api/org';

const NEW_CUSTOMER = { name: '', code: '', gstin: '', mobile: '', email: '' };

function Customers({ locationId, admin, onChange }: { locationId: string; admin: boolean; onChange: () => void }) {
  const [rows, setRows] = useState<Customer[]>([]);
  const [form, setForm] = useState(NEW_CUSTOMER);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => setRows(await listCustomers(locationId)), [locationId]);
  useEffect(() => { load().catch((e) => setError(reason(e, 'Could not load the customers.'))); }, [load]);

  async function act(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await load();
      onChange();
      return true;
    } catch (e) {
      setError(reason(e, 'That did not work. Please try again.'));
      return false;
    }
  }

  return (
    <div style={{ padding: '8px 0 8px 16px' }}>
      {rows.length === 0 && <div className="text-muted" style={{ fontSize: 13 }}>No customers yet.</div>}
      {rows.length > 0 && (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
                <th style={{ padding: '4px' }}>Name</th><th>Code</th><th>GSTIN</th><th>Mobile</th><th>Email</th><th />
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.id} style={{ borderTop: '1px solid var(--border-glass)' }}>
                  <td style={{ padding: '6px 4px' }}>{c.name}</td><td>{c.code ?? '—'}</td><td>{c.gstin ?? '—'}</td>
                  <td>{c.mobile ?? '—'}</td><td>{c.email ?? '—'}</td>
                  <td style={{ textAlign: 'right' }}>
                    {admin && <button className="btn-secondary" onClick={() => act(() => changeCustomer(c.id, { is_active: false }))}>Remove</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {admin && (
        <form style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}
          onSubmit={async (e) => {
            e.preventDefault();
            const body = Object.fromEntries(Object.entries(form).map(([k, v]) => [k, v.trim() || null]));
            if (await act(() => addCustomer(locationId, body))) setForm(NEW_CUSTOMER);
          }}>
          <input className="field-input" style={{ flex: '2 1 160px' }} required aria-label="Customer name" placeholder="Customer name"
            value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input className="field-input" style={{ flex: '1 1 90px' }} aria-label="Customer code" placeholder="Code"
            value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} />
          <input className="field-input" style={{ flex: '1 1 150px' }} aria-label="Customer GSTIN" placeholder="GSTIN"
            value={form.gstin} onChange={(e) => setForm({ ...form, gstin: e.target.value })} />
          <input className="field-input" style={{ flex: '1 1 120px' }} type="tel" aria-label="Customer mobile" placeholder="Mobile"
            value={form.mobile} onChange={(e) => setForm({ ...form, mobile: e.target.value })} />
          <input className="field-input" style={{ flex: '1 1 160px' }} type="email" aria-label="Customer email" placeholder="Email"
            value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          <button className="btn-secondary" type="submit"><Plus size={14} /> Add customer</button>
        </form>
      )}
      {error && <div role="alert" style={{ color: 'var(--danger)', fontSize: 13, marginTop: 6 }}>{error}</div>}
    </div>
  );
}

export default function OrgStructure({ admin, onWorkspacesChanged }: { admin: boolean; onWorkspacesChanged?: () => void }) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [form, setForm] = useState({ name: '', gstin: '' });
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(async () => setCompanies(await listCompanies()), []);
  useEffect(() => { load().catch((e) => setMessage({ text: reason(e, 'Could not load the companies.'), ok: false })); }, [load]);

  async function run(action: () => Promise<unknown>, done: string) {
    setMessage(null);
    try {
      await action();
      setMessage({ text: done, ok: true });
      await load();
      onWorkspacesChanged?.();
      return true;
    } catch (e) {
      setMessage({ text: reason(e, 'That did not work. Please try again.'), ok: false });
      return false;
    }
  }

  return (
    <div className="glass-card" style={{ marginTop: 16 }}>
      <h3 style={{ marginTop: 0, display: 'flex', alignItems: 'center', gap: 8 }}><Building size={18} /> Companies and locations</h3>
      <p className="text-muted" style={{ fontSize: 13, marginTop: 0 }}>
        Each company has its own GSTIN; each location (workspace) belongs to one company and keeps its own customers.
      </p>
      {message && (
        <div role="status" style={{ marginBottom: 8, color: message.ok ? 'var(--success, #4ade80)' : 'var(--danger)' }}>{message.text}</div>
      )}
      {companies.map((c) => (
        <div key={c.id} style={{ borderTop: '1px solid var(--border-glass)', padding: '10px 0' }}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            {admin ? (
              <>
                <input className="field-input" style={{ flex: '2 1 200px', fontWeight: 600 }} aria-label={`Name of company ${c.name}`} defaultValue={c.name}
                  onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== c.name) run(() => changeCompany(c.id, { name: v }), 'Company renamed.'); }} />
                <input className="field-input" style={{ flex: '1 1 170px' }} aria-label={`GSTIN of ${c.name}`} placeholder="GSTIN" defaultValue={c.gstin ?? ''}
                  onBlur={(e) => { const v = e.target.value.trim(); if (v !== (c.gstin ?? '')) run(() => changeCompany(c.id, { gstin: v || null }), `${c.name}: GSTIN saved.`); }} />
              </>
            ) : (
              <strong>{c.name}{c.gstin && <span className="text-muted" style={{ fontWeight: 400 }}> · {c.gstin}</span>}</strong>
            )}
          </div>
          {c.locations.map((loc) => (
            <div key={loc.id} style={{ paddingLeft: 12, marginTop: 6 }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 14 }}>
                <span style={{ minWidth: 140 }}>{loc.name}</span>
                <button className="btn-secondary" aria-expanded={open === loc.id} onClick={() => setOpen(open === loc.id ? null : loc.id)}>
                  <Users size={14} /> {loc.customers} customer(s)
                </button>
                {admin && companies.length > 1 && (
                  <select className="field-input" style={{ width: 'auto' }} aria-label={`Company of ${loc.name}`} value={c.id}
                    onChange={(e) => run(() => moveWorkspace(loc.id, e.target.value), `${loc.name} moved.`)}>
                    {companies.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                  </select>
                )}
              </div>
              {open === loc.id && <Customers locationId={loc.id} admin={admin} onChange={() => { load().catch(() => undefined); }} />}
            </div>
          ))}
        </div>
      ))}
      {admin && (
        <form style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 }}
          onSubmit={async (e) => {
            e.preventDefault();
            if (await run(() => addCompany({ name: form.name.trim(), gstin: form.gstin.trim() || null }), `${form.name.trim()} added.`)) {
              setForm({ name: '', gstin: '' });
            }
          }}>
          <input className="field-input" style={{ flex: '2 1 200px' }} required aria-label="New company name" placeholder="New company"
            value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input className="field-input" style={{ flex: '1 1 160px' }} aria-label="New company GSTIN" placeholder="GSTIN"
            value={form.gstin} onChange={(e) => setForm({ ...form, gstin: e.target.value })} />
          <button className="btn-secondary" type="submit"><Plus size={16} /> Add company</button>
        </form>
      )}
    </div>
  );
}
