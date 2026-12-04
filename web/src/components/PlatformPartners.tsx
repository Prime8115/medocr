import { useCallback, useEffect, useState } from 'react';
import { Handshake, Plus, X } from 'lucide-react';

import { reason } from '../api/org';
import { changePartner, createPartner, grantPartnerAdmin, listPartners, revokePartnerAdmin, type PlatformPartner } from '../api/partner';

/**
 * MediScan's platform admin: ERP partners and who administers each
 * (docs/PARTNER_TIER.md). Clients are moved to a partner on Organizations.
 */
export default function PlatformPartners() {
  const [partners, setPartners] = useState<PlatformPartner[]>([]);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [name, setName] = useState('');
  const [grant, setGrant] = useState<Record<string, string>>({});

  const load = useCallback(async () => setPartners(await listPartners()), []);

  useEffect(() => {
    load().catch((e) => setMessage({ text: reason(e, 'Could not load partners.'), ok: false }));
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

  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><Handshake size={24} /> ERP partners</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        A partner - an ERP vendor - onboards its own clients and connects them to its ERP. Its admins are ordinary users
        who also get the Partner console. Plans and validity stay here.
      </p>
      {message && (
        <div role="status" style={{ marginBottom: 12, color: message.ok ? 'var(--success, #4ade80)' : 'var(--danger)' }}>{message.text}</div>
      )}

      <form className="glass-card" style={{ marginBottom: 16, display: 'flex', gap: 8, flexWrap: 'wrap' }}
        onSubmit={async (e) => {
          e.preventDefault();
          if (await run(() => createPartner(name.trim()), `${name.trim()} added.`)) setName('');
        }}>
        <input className="field-input" style={{ flex: '1 1 240px' }} aria-label="Partner name" placeholder="Partner name, e.g. SohamERP"
          required value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn-primary" type="submit"><Plus size={16} /> Add partner</button>
      </form>

      <div className="glass-card" style={{ padding: 0, overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12, textTransform: 'uppercase' }}>
              <th style={{ padding: '8px 20px' }}>Partner</th><th>Clients</th><th>ERP receiver</th><th>Admins</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {partners.length === 0 && (
              <tr><td colSpan={5} className="text-muted" style={{ padding: 20 }}>No partners yet.</td></tr>
            )}
            {partners.map((p) => (
              <tr key={p.id} style={{ borderTop: '1px solid var(--border-glass)', verticalAlign: 'top' }}>
                <td style={{ padding: '10px 20px' }}>{p.name}</td>
                <td style={{ paddingTop: 10 }}>{p.clients}</td>
                <td style={{ paddingTop: 10, fontSize: 12, wordBreak: 'break-all', maxWidth: 260 }}>
                  {p.receiver_url ?? <span className="text-muted">Not set</span>}
                </td>
                <td style={{ paddingTop: 6 }}>
                  {p.admins.map((a) => (
                    <div key={a.id} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      {a.email}
                      <button aria-label={`Remove ${a.email}`} title="Remove admin" style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'inherit' }}
                        onClick={() => run(() => revokePartnerAdmin(p.id, a.id), `${a.email} is no longer a ${p.name} admin.`)}>
                        <X size={14} />
                      </button>
                    </div>
                  ))}
                  <form style={{ display: 'flex', gap: 6, marginTop: 4 }} onSubmit={async (e) => {
                    e.preventDefault();
                    const email = (grant[p.id] ?? '').trim();
                    if (email && await run(() => grantPartnerAdmin(p.id, email), `${email} now administers ${p.name}.`)) {
                      setGrant({ ...grant, [p.id]: '' });
                    }
                  }}>
                    <input className="field-input" type="email" aria-label={`New admin for ${p.name}`} placeholder="Existing user's email"
                      value={grant[p.id] ?? ''} onChange={(e) => setGrant({ ...grant, [p.id]: e.target.value })} />
                    <button className="btn-secondary" type="submit">Add</button>
                  </form>
                </td>
                <td style={{ paddingTop: 6 }}>
                  <button className={p.is_active ? 'btn-secondary' : 'btn-primary'}
                    onClick={() => run(() => changePartner(p.id, { is_active: !p.is_active }), `${p.name} ${p.is_active ? 'switched off' : 'switched on'}.`)}>
                    {p.is_active ? 'Active - switch off' : 'Off - switch on'}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
