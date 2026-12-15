import { Fragment, useCallback, useEffect, useState } from 'react';
import { ChevronDown, ChevronRight, Handshake, Link2, Plus, RefreshCw } from 'lucide-react';

import type { Plan } from '../api/org';
import { reason } from '../api/org';
import {
  connectClient, createClient, getPartner, listClients, listSoftware, partnerAnalytics, partnerPlans, setClientActive, setErpRef,
  setReceiver, type PartnerAnalytics, type PartnerClient, type PartnerSummary, type SoftwareProduct,
} from '../api/partner';
import ClientStructure from './ClientStructure';
import SoftwareProducts from './SoftwareProducts';

const EMPTY = { name: '', plan: 'growth', workspace_name: '', erp_ref: '', admin_email: '', admin_password: '' };

/**
 * An ERP partner's console (docs/PARTNER_TIER.md): its ERP receiver, its
 * clients with their ERP client IDs and connections, and their usage. A
 * partner never sees its clients' bills.
 */
export default function PartnerConsole() {
  const [partner, setPartner] = useState<PartnerSummary | null>(null);
  const [clients, setClients] = useState<PartnerClient[]>([]);
  const [plans, setPlans] = useState<Record<string, Plan>>({});
  const [usage, setUsage] = useState<PartnerAnalytics | null>(null);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [secret, setSecret] = useState<string | null>(null);
  const [receiverUrl, setReceiverUrl] = useState('');
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [products, setProducts] = useState<SoftwareProduct[]>([]);
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(async () => {
    const p = await getPartner();
    setPartner(p);
    setReceiverUrl((v) => v || p.receiver_url || '');
    setClients(await listClients());
    setProducts(await listSoftware().catch(() => []));
    setPlans(await partnerPlans());
    setUsage(await partnerAnalytics(30).catch(() => null));
  }, []);

  useEffect(() => {
    load().catch((e) => setMessage({ text: reason(e, 'Could not load the partner console.'), ok: false }));
  }, [load]);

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

  async function saveReceiver(rotate: boolean) {
    await run(async () => {
      const saved = await setReceiver({ url: receiverUrl.trim(), rotate_secret: rotate });
      setSecret(saved.secret ?? null);
    }, rotate ? 'Receiver saved and a new signing secret made.' : 'Receiver saved. Connected clients follow it.');
  }

  const stats = new Map((usage?.clients ?? []).map((c) => [c.id, c.stats]));

  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><Handshake size={24} /> {partner?.name ?? 'Partner'}</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        Your clients each have their own organisation, users and bills. Here you onboard them, give each workspace its
        ERP client ID and connect it to your ERP. Their bills stay with them.
      </p>
      {message && (
        <div role="status" style={{ marginBottom: 12, color: message.ok ? 'var(--success, #4ade80)' : 'var(--danger)' }}>{message.text}</div>
      )}

      {usage && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12, marginBottom: 16 }}>
          {[['Clients', usage.partner.clients], ['Workspaces', usage.partner.workspaces],
            ['Active in 30 days', usage.partner.clients_with_activity], ['Bills in 30 days', usage.totals.documents],
            ['Approved', usage.totals.approved]].map(([label, value]) => (
            <div key={label} className="glass-card" style={{ padding: 14 }}>
              <div className="text-muted" style={{ fontSize: 12 }}>{label}</div>
              <div style={{ fontSize: 24, fontWeight: 600 }}>{value}</div>
            </div>
          ))}
        </div>
      )}

      <div className="glass-card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0, display: 'flex', alignItems: 'center', gap: 8 }}><Link2 size={18} /> Your ERP receiver</h3>
        <p className="text-muted" style={{ fontSize: 13 }}>
          One HTTPS address for all your clients. Put <code>{'{erp_ref}'}</code> in it to address each client by its
          ERP client ID; every bill also names its workspace and ERP client ID. All deliveries are signed with one secret.
        </p>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <input className="field-input" style={{ flex: '1 1 320px' }} aria-label="Receiver URL"
            placeholder="https://erp.example.com/mediscan/{erp_ref}" value={receiverUrl}
            onChange={(e) => setReceiverUrl(e.target.value)} />
          <button className="btn-primary" disabled={!receiverUrl.trim()} onClick={() => saveReceiver(false)}>Save</button>
          {partner?.has_secret && (
            <button className="btn-secondary" onClick={() => saveReceiver(true)}><RefreshCw size={14} /> New secret</button>
          )}
        </div>
        {secret && (
          <div style={{ marginTop: 12 }}>
            <div className="text-muted" style={{ fontSize: 12 }}>Signing secret - copy it into your ERP now; it is not shown again.</div>
            <code style={{ wordBreak: 'break-all' }} data-testid="partner-secret">{secret}</code>
          </div>
        )}
      </div>

      <SoftwareProducts products={products} run={run} />

      <div className="glass-card" style={{ marginBottom: 16 }}>
        <button className="btn-primary" onClick={() => setCreating((v) => !v)}><Plus size={16} /> New client</button>
        {creating && (
          <form style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, marginTop: 12 }}
            onSubmit={async (e) => {
              e.preventDefault();
              const body = { ...form, workspace_name: form.workspace_name || undefined, erp_ref: form.erp_ref || null,
                connect: Boolean(partner?.receiver_url) };
              if (await run(() => createClient(body), `${form.name} onboarded.`)) {
                setCreating(false);
                setForm(EMPTY);
              }
            }}>
            <label>Client name<input className="field-input" required value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label>Plan<select className="field-input" value={form.plan} onChange={(e) => setForm({ ...form, plan: e.target.value })}>
              {Object.entries(plans).map(([k, p]) => <option key={k} value={k}>{p.label} ({p.users} users, {p.workspaces} workspaces)</option>)}
            </select></label>
            <label>ERP client ID<input className="field-input" value={form.erp_ref} placeholder="Your ID for this client"
              onChange={(e) => setForm({ ...form, erp_ref: e.target.value })} /></label>
            <label>First workspace (optional)<input className="field-input" placeholder="Defaults to the name" value={form.workspace_name}
              onChange={(e) => setForm({ ...form, workspace_name: e.target.value })} /></label>
            <label>Admin email<input className="field-input" type="email" required value={form.admin_email}
              onChange={(e) => setForm({ ...form, admin_email: e.target.value })} /></label>
            <label>Admin temporary password<input className="field-input" type="password" minLength={8} required value={form.admin_password}
              onChange={(e) => setForm({ ...form, admin_password: e.target.value })} /></label>
            <div><button className="btn-primary" type="submit">Onboard client</button></div>
          </form>
        )}
      </div>

      <div className="glass-card" style={{ padding: 0, overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12, textTransform: 'uppercase' }}>
              <th style={{ padding: '8px 20px' }}>Client</th><th>Plan</th><th>Workspaces and ERP client IDs</th><th>Bills (30 days)</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {clients.length === 0 && (
              <tr><td colSpan={5} className="text-muted" style={{ padding: 20 }}>No clients yet.</td></tr>
            )}
            {clients.map((c) => (
              <Fragment key={c.id}>
              <tr style={{ borderTop: '1px solid var(--border-glass)', verticalAlign: 'top' }}>
                <td style={{ padding: '10px 20px' }}>
                  <button style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', padding: 0, display: 'flex', alignItems: 'center', gap: 4, font: 'inherit' }}
                    aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>
                    {open === c.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {c.name}
                  </button>
                  {c.admin_email && <div className="text-muted" style={{ fontSize: 12 }}>{c.admin_email}</div>}
                  <div className="text-muted" style={{ fontSize: 12 }}>
                    {products.filter((p) => (c.software_ids ?? []).includes(p.id)).map((p) => p.name).join(', ') || 'No software set'}
                  </div>
                </td>
                <td style={{ paddingTop: 10 }}>{c.plan_label}{c.expired && <div style={{ color: 'var(--danger)', fontSize: 12 }}>Expired</div>}</td>
                <td style={{ paddingTop: 6 }}>
                  {c.workspaces.map((w) => (
                    <div key={w.id} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                      <span style={{ minWidth: 120 }}>{w.name}</span>
                      <input className="field-input" style={{ width: 140 }} aria-label={`ERP client ID of ${w.name}`}
                        defaultValue={w.erp_ref ?? ''} placeholder="ERP client ID"
                        onBlur={(e) => {
                          const v = e.target.value.trim();
                          if (v !== (w.erp_ref ?? '')) run(() => setErpRef(c.id, w.id, v), `${w.name}: ERP client ID saved.`);
                        }} />
                      <span style={{ fontSize: 12, color: w.connected ? 'var(--success, #4ade80)' : 'var(--text-muted, #999)' }}>
                        {w.connected ? 'Connected' : 'Not connected'}
                      </span>
                    </div>
                  ))}
                  {partner?.receiver_url && c.workspaces.some((w) => !w.connected) && (
                    <button className="btn-secondary" onClick={() => run(() => connectClient(c.id), `${c.name} connected to your ERP.`)}>
                      Connect to ERP
                    </button>
                  )}
                </td>
                <td style={{ paddingTop: 10 }}>{stats.get(c.id)?.documents ?? 0}</td>
                <td style={{ paddingTop: 6 }}>
                  <button className={c.is_active ? 'btn-secondary' : 'btn-primary'}
                    onClick={() => run(() => setClientActive(c.id, !c.is_active), `${c.name} ${c.is_active ? 'suspended' : 'reactivated'}.`)}>
                    {c.is_active ? 'Active - suspend' : 'Suspended - reactivate'}
                  </button>
                </td>
              </tr>
              {open === c.id && (
                <tr><td colSpan={5}><ClientStructure client={c} products={products} run={run} /></td></tr>
              )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
