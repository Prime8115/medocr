/**
 * Keys for another program - MRBuddy, say - to use the invoice API for one
 * workspace (docs/INVOICE_API.md). A key is shown once, when it is made.
 */
import { useCallback, useEffect, useState } from 'react';
import { KeyRound } from 'lucide-react';

import { type ApiKey, type Workspace, createApiKey, listApiKeys, reason, revokeApiKey } from '../api/org';

export default function ApiKeys({ workspaces, software = [] }: { workspaces: Workspace[]; software?: { code: string; name: string }[] }) {
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [name, setName] = useState('');
  const [workspace, setWorkspace] = useState('');
  const [softwareCode, setSoftwareCode] = useState('');
  const [made, setMade] = useState<ApiKey | null>(null);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);

  const load = useCallback(async () => setKeys(await listApiKeys()), []);
  useEffect(() => {
    load().catch((e) => setMessage({ text: reason(e, 'Could not load the API keys.'), ok: false }));
  }, [load]);
  useEffect(() => {
    if (!workspace && workspaces.length) setWorkspace(workspaces[0].id);
  }, [workspace, workspaces]);

  async function make(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);
    try {
      setMade(await createApiKey(name.trim(), workspace, softwareCode || undefined));
      setName('');
      await load();
    } catch (err) {
      setMessage({ text: reason(err, 'Could not make the key.'), ok: false });
    }
  }

  async function revoke(id: string) {
    setMessage(null);
    try {
      await revokeApiKey(id);
      setConfirm(null);
      if (made?.id === id) setMade(null);
      setMessage({ text: 'Key revoked. Programs using it can no longer sign in.', ok: true });
      await load();
    } catch (err) {
      setMessage({ text: reason(err, 'Could not revoke the key.'), ok: false });
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setMessage({ text: 'Key copied.', ok: true });
    } catch {
      setMessage({ text: 'Select the key and copy it.', ok: false });
    }
  }

  return (
    <div className="glass-card" style={{ marginTop: 16 }}>
      <h3 style={{ marginTop: 0, display: 'flex', alignItems: 'center', gap: 8 }}><KeyRound size={18} /> API keys</h3>
      <p className="text-muted" style={{ fontSize: 14, marginTop: 0 }}>
        For another program, such as MRBuddy, to upload and approve this organisation's invoices through the
        invoice API. Each key works in one workspace and acts for you.
      </p>
      <form onSubmit={make} style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <label style={{ flex: '1 1 200px' }}>Name<input className="field-input" required maxLength={120}
          placeholder="MRBuddy" value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label style={{ flex: '1 1 200px' }}>Workspace<select className="field-input" value={workspace}
          onChange={(e) => setWorkspace(e.target.value)}>
          {workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </select></label>
        {software.length > 1 && (
          <label style={{ flex: '1 1 200px' }}>Software<select className="field-input" value={softwareCode}
            onChange={(e) => setSoftwareCode(e.target.value)}>
            <option value="">Named on each upload</option>
            {software.map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
          </select></label>
        )}
        <button className="btn-primary" type="submit" disabled={!name.trim() || !workspace}>Make key</button>
      </form>

      {made?.key && (
        <div role="status" style={{ marginTop: 14, padding: 12, border: '1px solid var(--success, #4ade80)', borderRadius: 8 }}>
          <div style={{ fontSize: 14, marginBottom: 6 }}>
            Copy this key now. It is shown only once; if it is lost, make a new one.
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <code style={{ overflowWrap: 'anywhere', fontSize: 13 }}>{made.key}</code>
            <button className="btn-secondary" type="button" onClick={() => copy(made.key!)}>Copy</button>
            <button className="btn-secondary" type="button" onClick={() => setMade(null)}>Done</button>
          </div>
        </div>
      )}

      {message && (
        <div role="status" style={{ marginTop: 10, color: message.ok ? 'var(--success, #4ade80)' : 'var(--danger)' }}>{message.text}</div>
      )}

      {keys.length > 0 && (
        <div style={{ overflowX: 'auto', marginTop: 14 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
            <thead>
              <tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
                <th style={{ padding: '6px 4px' }}>Name</th><th>Key</th><th>Workspace</th><th>Last used</th><th />
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id} style={{ borderTop: '1px solid var(--border-glass)' }}>
                  <td style={{ padding: '8px 4px' }}>{k.name}</td>
                  <td><code>{k.prefix}…</code></td>
                  <td>{k.workspace_name ?? '—'}</td>
                  <td>{k.last_used_at ? new Date(k.last_used_at).toLocaleString() : 'Never'}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {confirm === k.id ? (
                      <>
                        <button className="btn-secondary" style={{ color: 'var(--danger)', marginRight: 6 }}
                          onClick={() => revoke(k.id)}>Revoke {k.name}</button>
                        <button className="btn-secondary" onClick={() => setConfirm(null)}>Keep</button>
                      </>
                    ) : (
                      <button className="btn-secondary" onClick={() => setConfirm(k.id)}>Revoke</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
