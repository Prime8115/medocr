/** The keys the partner's server calls MediScan with: one per software and environment. */
import { useCallback, useEffect, useState } from 'react';
import { KeyRound, Plus } from 'lucide-react';

import { listSoftware, type SoftwareProduct } from '../api/partner';
import {
  addApiClient, apiClientLog, changeApiClient, listApiClients, newWebhookSecret, regenerateApiClient,
  type ApiClient, type DeliveryMode, type KeyEvent, type KeySettings,
} from '../api/partnerKeys';
import { useRunner } from '../lib/useRunner';
import NoticeLine from './NoticeLine';

const cell = { padding: '8px 8px', verticalAlign: 'top' as const };
const BLANK = { ips: '', webhook_url: '', delivery_mode: 'POLLING' as DeliveryMode, expires_on: '' };
const MODES: Record<DeliveryMode, string> = { POLLING: 'Your server asks for results', WEBHOOK: 'MediScan calls your webhook', BOTH: 'Both' };

/** One address or range on each line, with an optional note after it. */
function readIps(text: string): KeySettings['ips'] {
  return text.split(/\n|,/).map((l) => l.trim()).filter(Boolean).map((line) => {
    const [address, ...note] = line.split(/\s+/);
    return { address, description: note.join(' ') || null };
  });
}
const settingsOf = (f: typeof BLANK): KeySettings => ({ ips: readIps(f.ips), webhook_url: f.webhook_url.trim() || null,
  delivery_mode: f.delivery_mode, expires_on: f.expires_on || null });

function Fields({ form, setForm }: { form: typeof BLANK; setForm: (f: typeof BLANK) => void }) {
  return <>
    <label>Allowed IP addresses, one on each line<textarea className="field-input" rows={2} placeholder={'203.0.113.10 server 1\n203.0.113.11 server 2'}
      value={form.ips} onChange={(e) => setForm({ ...form, ips: e.target.value })} /></label>
    <label>How results reach you<select className="field-input" value={form.delivery_mode} onChange={(e) => setForm({ ...form, delivery_mode: e.target.value as DeliveryMode })}>
      {(Object.keys(MODES) as DeliveryMode[]).map((m) => <option key={m} value={m}>{MODES[m]}</option>)}</select></label>
    {form.delivery_mode !== 'POLLING' && <label>Webhook URL<input className="field-input" type="url" placeholder="https://api.example.in/mediscan/callback"
      value={form.webhook_url} onChange={(e) => setForm({ ...form, webhook_url: e.target.value })} /></label>}
    <label>Expires on (optional)<input className="field-input" type="date" value={form.expires_on} onChange={(e) => setForm({ ...form, expires_on: e.target.value })} /></label>
  </>;
}

function Secrets({ shown, onClose }: { shown: ApiClient; onClose: () => void }) {
  return (
    <div className="glass-card" role="alert" style={{ marginBottom: 16, borderColor: 'var(--warning)' }}>
      <h3>Copy these now. They are not shown again.</h3>
      <dl style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '6px 16px', margin: 0, overflowWrap: 'anywhere' }}>
        <dt>Client ID</dt><dd style={{ margin: 0 }}><code>{shown.client_id}</code></dd>
        {shown.client_secret && <><dt>Client secret</dt><dd style={{ margin: 0 }}><code>{shown.client_secret}</code></dd></>}
        {shown.webhook_secret && <><dt>Webhook signing secret</dt><dd style={{ margin: 0 }}><code>{shown.webhook_secret}</code></dd></>}
      </dl>
      <p className="text-muted">Keep them on your server only, never in an app or an installer.</p>
      <button className="btn-secondary" onClick={onClose}>I have copied them</button>
    </div>
  );
}

function Detail({ client, run, show }: { client: ApiClient; run: ReturnType<typeof useRunner>['run']; show: (c: ApiClient) => void }) {
  const [form, setForm] = useState({ ips: client.ips.map((i) => [i.address, i.description].filter(Boolean).join(' ')).join('\n'),
    webhook_url: client.webhook_url ?? '', delivery_mode: client.delivery_mode, expires_on: client.expires_on ?? '' });
  const [log, setLog] = useState<KeyEvent[]>([]);
  useEffect(() => { apiClientLog(client.id).then(setLog).catch(() => setLog([])); }, [client]);
  const regenerate = (keepOld: boolean) => run(async () => show(await regenerateApiClient(client.id, keepOld)),
    keepOld ? 'New secret made. The old one works for 7 more days.' : 'New secret made. The old one has stopped.');
  return (
    <div style={{ padding: '12px 0 16px' }}>
      <form style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 10, alignItems: 'start' }}
        onSubmit={(e) => { e.preventDefault(); void run(() => changeApiClient(client.id, settingsOf(form)), `${client.client_id} saved.`); }}>
        <Fields form={form} setForm={setForm} />
        <div><button className="btn-primary" type="submit">Save changes</button></div>
      </form>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', margin: '14px 0' }}>
        <button className="btn-secondary" onClick={() => regenerate(true)}>Regenerate secret</button>
        <button className="btn-danger" onClick={() => regenerate(false)}>Secret leaked: replace it now</button>
        <button className="btn-secondary" onClick={() => run(async () => show(await newWebhookSecret(client.id)), 'New webhook signing secret made.')}>New webhook secret</button>
      </div>
      <strong style={{ fontSize: 13 }}>Recent use</strong>
      <div style={{ maxHeight: 200, overflowY: 'auto', fontSize: 13 }}>
        {log.length === 0 ? <span className="text-muted">Nothing yet.</span> : log.map((e) => (
          <div key={e.id}>{new Date(e.at).toLocaleString()} · {e.event.replaceAll('_', ' ').toLowerCase()}{e.ip ? ` · ${e.ip}` : ''}{e.reason ? ` · ${e.reason}` : ''}</div>
        ))}
      </div>
    </div>
  );
}

export default function ApiCredentials() {
  const [clients, setClients] = useState<ApiClient[]>([]);
  const [software, setSoftware] = useState<SoftwareProduct[]>([]);
  const [form, setForm] = useState({ ...BLANK, software_id: '', environment: 'UAT' });
  const [shown, setShown] = useState<ApiClient | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  const load = useCallback(async () => {
    const [c, s] = await Promise.all([listApiClients(), listSoftware()]);
    setClients(c);
    setSoftware(s.filter((p) => p.is_active));
  }, []);
  const { notice, setNotice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setNotice({ text: 'Could not load the credentials.', ok: false })); }, [load, setNotice]);

  const state = (c: ApiClient) => (!c.is_active ? 'Disabled' : c.expired ? 'Expired' : c.locked ? 'Locked for 15 minutes' : 'Active');
  const ready = software.filter((p) => p.business_type_id);
  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><KeyRound size={24} /> API credentials</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        Your central server signs in to MediScan with these. Make one for each software, for testing (UAT) and for real use (LIVE).
        A LIVE key works only from the addresses you list.
      </p>
      <NoticeLine notice={notice} />
      {shown && <Secrets shown={shown} onClose={() => setShown(null)} />}

      <form className="glass-card" style={{ marginBottom: 16, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 10, alignItems: 'start' }}
        onSubmit={async (e) => {
          e.preventDefault();
          if (await run(async () => setShown(await addApiClient({ ...settingsOf(form), software_id: form.software_id, environment: form.environment })),
            'Credentials made.')) setForm({ ...BLANK, software_id: '', environment: 'UAT' });
        }}>
        <label>Software<select className="field-input" required value={form.software_id} onChange={(e) => setForm({ ...form, software_id: e.target.value })}>
          <option value="">Choose…</option>{ready.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
          {ready.length < software.length && <span className="text-muted">A software product needs a business type first, on the clients page.</span>}
        </label>
        <label>Environment<select className="field-input" value={form.environment} onChange={(e) => setForm({ ...form, environment: e.target.value })}>
          <option value="UAT">UAT - testing</option><option value="LIVE">LIVE</option></select></label>
        <Fields form={form} setForm={(f) => setForm({ ...form, ...f })} />
        <div><button className="btn-primary" type="submit"><Plus size={16} /> Generate credentials</button></div>
      </form>

      <div className="glass-card" style={{ overflowX: 'auto' }}>
        {clients.length === 0 ? <p className="text-muted" style={{ margin: 0 }}>No credentials yet.</p> : (
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
            <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
              <th style={cell}>Software</th><th style={cell}>Env.</th><th style={cell}>Client ID</th><th style={cell}>Allowed IPs</th><th style={cell}>Expiry</th><th style={cell}>Last used</th><th style={cell}>Status</th><th />
            </tr></thead>
            {clients.map((c) => (
              <tbody key={c.id}>
                <tr style={{ borderTop: '1px solid var(--border-glass)', opacity: c.is_active ? 1 : 0.55 }}>
                  <td style={cell}>{c.software}{c.business_type && <span className="text-muted"> ({c.business_type})</span>}</td>
                  <td style={cell}>{c.environment}</td><td style={cell}><code>{c.client_id}</code></td>
                  <td style={cell}>{c.ips.map((i) => i.address).join(', ') || 'Any'}</td><td style={cell}>{c.expires_on ?? 'None'}</td>
                  <td style={cell}>{c.last_used_at ? `${new Date(c.last_used_at).toLocaleString()} · ${c.last_used_ip ?? ''}` : 'Never'}</td>
                  <td style={cell}>{state(c)}</td>
                  <td style={{ ...cell, textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <button className="btn-secondary" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>Manage</button>
                    <button className="btn-secondary" style={{ marginLeft: 6 }} onClick={() => run(() => changeApiClient(c.id, { is_active: !c.is_active }),
                      c.is_active ? `${c.client_id} disabled. Its tokens have stopped too.` : `${c.client_id} enabled.`)}>{c.is_active ? 'Disable' : 'Enable'}</button>
                  </td>
                </tr>
                {open === c.id && <tr><td colSpan={8} style={{ padding: '0 8px' }}><Detail client={c} run={run} show={setShown} /></td></tr>}
              </tbody>
            ))}
          </table>
        )}
      </div>
    </div>
  );
}
