/**
 * One client, as its partner arranges it: the software it uses, its companies,
 * and the locations (workspaces) under each. Never its bills.
 */
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Plus } from 'lucide-react';

import { addClientCompany, addClientLocation, setClientSoftware, type PartnerClient, type SoftwareProduct } from '../api/partner';

export default function ClientStructure({ client, products, run }: {
  client: PartnerClient;
  products: SoftwareProduct[];
  run: (action: () => Promise<unknown>, done: string) => Promise<boolean>;
}) {
  const [company, setCompany] = useState({ name: '', gstin: '' });
  const [location, setLocation] = useState({ name: '', company_id: '', erp_ref: '' });
  const using = client.software_ids ?? [];
  const companies = client.companies ?? [];
  const firstCompany = companies[0]?.id;

  function toggle(id: string) {
    const next = using.includes(id) ? using.filter((x) => x !== id) : [...using, id];
    const product = products.find((p) => p.id === id);
    return run(() => setClientSoftware(client.id, next),
      `${client.name} ${using.includes(id) ? 'no longer uses' : 'uses'} ${product?.name ?? 'the product'}.`);
  }

  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 16, padding: '4px 20px 16px' }}>
      <div>
        <div className="text-muted" style={{ fontSize: 12, marginBottom: 6 }}>Software used</div>
        {products.length === 0 && <div className="text-muted" style={{ fontSize: 13 }}>Add your software products above first.</div>}
        {products.filter((p) => p.is_active || using.includes(p.id)).map((p) => (
          <label key={p.id} style={{ display: 'block', fontSize: 14 }}>
            <input type="checkbox" checked={using.includes(p.id)} onChange={() => toggle(p.id)} /> {p.name} <code style={{ fontSize: 12 }}>{p.code}</code>
            {using.includes(p.id) && (
              <Link style={{ marginLeft: 8, fontSize: 13 }} to={`/partner/clients/${client.id}/software/${p.id}/fields`}>Field settings</Link>
            )}
          </label>
        ))}
      </div>

      <div>
        <div className="text-muted" style={{ fontSize: 12, marginBottom: 6 }}>Companies and their locations</div>
        {companies.map((c) => (
          <div key={c.id} style={{ marginBottom: 8 }}>
            <div style={{ fontWeight: 600, fontSize: 14 }}>{c.name}{c.gstin && <span className="text-muted" style={{ fontWeight: 400 }}> · {c.gstin}</span>}</div>
            {client.workspaces.filter((w) => (w.company_id ?? firstCompany) === c.id).map((w) => (
              <div key={w.id} style={{ fontSize: 13, paddingLeft: 12 }}>{w.name}{w.erp_ref ? ` (${w.erp_ref})` : ''}</div>
            ))}
          </div>
        ))}
        <form style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}
          onSubmit={async (e) => {
            e.preventDefault();
            if (await run(() => addClientCompany(client.id, { name: company.name.trim(), gstin: company.gstin.trim() || null }),
              `${company.name.trim()} added to ${client.name}.`)) setCompany({ name: '', gstin: '' });
          }}>
          <input className="field-input" style={{ flex: '2 1 140px' }} required aria-label={`New company for ${client.name}`}
            placeholder="New company" value={company.name} onChange={(e) => setCompany({ ...company, name: e.target.value })} />
          <input className="field-input" style={{ flex: '1 1 120px' }} aria-label={`GSTIN of the new company for ${client.name}`}
            placeholder="GSTIN" value={company.gstin} onChange={(e) => setCompany({ ...company, gstin: e.target.value })} />
          <button className="btn-secondary" type="submit"><Plus size={14} /> Company</button>
        </form>
        <form style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}
          onSubmit={async (e) => {
            e.preventDefault();
            if (await run(() => addClientLocation(client.id, {
              name: location.name.trim(), company_id: location.company_id || firstCompany, erp_ref: location.erp_ref.trim() || null,
            }), `${location.name.trim()} added to ${client.name}.`)) setLocation({ name: '', company_id: '', erp_ref: '' });
          }}>
          <input className="field-input" style={{ flex: '2 1 140px' }} required aria-label={`New location for ${client.name}`}
            placeholder="New location" value={location.name} onChange={(e) => setLocation({ ...location, name: e.target.value })} />
          <select className="field-input" style={{ flex: '1 1 140px' }} aria-label={`Company of the new location for ${client.name}`}
            value={location.company_id || firstCompany || ''} onChange={(e) => setLocation({ ...location, company_id: e.target.value })}>
            {companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <input className="field-input" style={{ flex: '1 1 100px' }} aria-label={`ERP client ID of the new location for ${client.name}`}
            placeholder="ERP client ID" value={location.erp_ref} onChange={(e) => setLocation({ ...location, erp_ref: e.target.value })} />
          <button className="btn-secondary" type="submit" disabled={client.workspaces_used >= client.workspaces_allowed}
            title={client.workspaces_used >= client.workspaces_allowed ? `The ${client.plan_label} plan allows ${client.workspaces_allowed} workspace(s).` : undefined}>
            <Plus size={14} /> Location
          </button>
        </form>
      </div>
    </div>
  );
}
