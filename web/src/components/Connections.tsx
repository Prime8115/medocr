import { useEffect, useState } from 'react';
import { Columns3, Copy, KeyRound, Link2, Pencil, Plus, Power, Trash2, Zap } from 'lucide-react';

import {
  createConnector,
  deleteConnector,
  errorDetail,
  getConnectorOptions,
  listConnectors,
  rotateConnectorSecret,
  testConnector,
  olderVersion,
  updateConnector,
  type Connector,
  type ConnectorOptions,
  type ConnectorType,
  type ErpOption,
} from '../api/connectors';
import ColumnEditor from './ColumnEditor';

const TYPE_LABEL: Record<ConnectorType, string> = {
  webhook: 'ERP connection (webhook / REST API)',
  file_export: 'File export (CSV / JSON / Tally)',
  desktop_agent: 'Desktop agent (Windows)',
};

const DEFAULT_ERPS: ErpOption[] = [
  { id: 'sohamerp', label: 'SohamERP', requires_secret: true },
  { id: 'other', label: 'Other ERP or software (webhook)', requires_secret: false },
];

const PROFILE_LABEL: Record<string, string> = {
  generic: 'Generic',
  marg: 'Marg ERP',
  vyapar: 'Vyapar',
  tally: 'Tally',
};

const FORMAT_LABEL: Record<string, string> = {
  csv: 'CSV', json: 'JSON', tally_xml: 'Tally XML (basic)',
  tally_prime_xml: 'Tally purchase XML (pilot)', both: 'CSV + JSON',
};

type Note = { text: string; ok: boolean };

function erpLabel(c: Connector, erps: ErpOption[]): string {
  if (c.type !== 'webhook') return TYPE_LABEL[c.type];
  const erp = erps.find((e) => e.id === (c.config.erp ?? 'other'));
  return erp ? erp.label : TYPE_LABEL.webhook;
}

/** Shown once, right after MediScan makes a signing secret. */
function SecretOnce({ secret, onDone }: { secret: string; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="glass-card" style={{ marginBottom: 16, borderColor: 'var(--primary-color)' }}>
      <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <KeyRound size={18} color="var(--primary-color)" /> Signing secret — copy it now
      </h3>
      <div className="text-muted" style={{ marginBottom: 12 }}>
        Give this to the ERP team through a secure channel. They enter the same secret in the ERP to verify
        MediScan's <code>X-MediScan-Signature</code>. It is not shown again; make a new one if it is lost.
      </div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <code style={{ fontFamily: 'monospace', wordBreak: 'break-all', flex: 1, minWidth: 200 }}>{secret}</code>
        <button className="btn-secondary" type="button" style={{ display: 'flex', alignItems: 'center', gap: 6 }}
          onClick={() => { navigator.clipboard?.writeText(secret).then(() => setCopied(true)).catch(() => undefined); }}>
          <Copy size={14} /> {copied ? 'Copied' : 'Copy'}
        </button>
        <button className="btn-primary" type="button" onClick={onDone}>Done</button>
      </div>
    </div>
  );
}

function EditForm({ c, onSaved, onCancel }: { c: Connector; onSaved: () => void; onCancel: () => void }) {
  const [name, setName] = useState(c.name);
  const [url, setUrl] = useState(String(c.config.url ?? ''));
  const [secret, setSecret] = useState('');
  const [note, setNote] = useState<Note | null>(null);
  const [saving, setSaving] = useState(false);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setNote(null);
    try {
      await updateConnector(c.id, {
        name,
        ...(c.type === 'webhook' ? { config: { url } } : {}),
        ...(secret.trim() ? { secret: secret.trim() } : {}),
      });
      onSaved();
    } catch (err) {
      setNote({ text: errorDetail(err, 'Could not save the connection.'), ok: false });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} style={{ marginTop: 16 }}>
      <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Name</label>
      <input className="input-field" style={{ marginBottom: 12 }} value={name} onChange={(e) => setName(e.target.value)} required />
      {c.type === 'webhook' && (
        <>
          <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Endpoint URL</label>
          <input className="input-field" style={{ marginBottom: 12 }} value={url} onChange={(e) => setUrl(e.target.value)} required />
          <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Replace signing secret (leave blank to keep)</label>
          <input className="input-field" style={{ marginBottom: 12 }} value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="The secret configured in the ERP" />
        </>
      )}
      {note && <div style={{ marginBottom: 12, color: 'var(--danger)' }}>{note.text}</div>}
      <div style={{ display: 'flex', gap: 8 }}>
        <button className="btn-primary" type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        <button className="btn-secondary" type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

export default function Connections() {
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [options, setOptions] = useState<ConnectorOptions | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [notes, setNotes] = useState<Record<string, Note>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [columnsFor, setColumnsFor] = useState<string | null>(null);
  const [newSecret, setNewSecret] = useState<string | null>(null);

  // New connection form
  const [type, setType] = useState<ConnectorType>('webhook');
  const [erp, setErp] = useState<ErpOption['id']>('sohamerp');
  const [name, setName] = useState('SohamERP');
  const [url, setUrl] = useState('');
  const [secretMode, setSecretMode] = useState<'generate' | 'own' | 'none'>('generate');
  const [secret, setSecret] = useState('');
  const [outputDir, setOutputDir] = useState('');
  const [format, setFormat] = useState('csv');
  const [profile, setProfile] = useState('generic');
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const erps = options?.erps ?? DEFAULT_ERPS;
  const erpChoice = erps.find((e) => e.id === erp) ?? erps[0];

  async function load() {
    setLoading(true);
    setLoadError(null);
    try {
      const [conns, opts] = await Promise.all([listConnectors(), getConnectorOptions()]);
      setConnectors(conns);
      setOptions(opts);
    } catch (err) {
      setLoadError(errorDetail(err, 'Could not load connections.'));
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    load();
  }, []);

  function note(id: string, value: Note) {
    setNotes((p) => ({ ...p, [id]: value }));
  }

  function chooseErp(id: ErpOption['id']) {
    setErp(id);
    const chosen = erps.find((e) => e.id === id);
    if (chosen?.requires_secret && secretMode === 'none') setSecretMode('generate');
    if (!name.trim() || name === 'SohamERP' || name === 'My ERP') setName(id === 'sohamerp' ? 'SohamERP' : 'My ERP');
  }

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setFormError(null);
    try {
      const config: Record<string, unknown> = {};
      let body: Parameters<typeof createConnector>[0] = { type, name, config };
      if (type === 'webhook') {
        config.url = url.trim();
        config.erp = erp;
        body = {
          ...body,
          secret: secretMode === 'own' ? secret.trim() || undefined : undefined,
          generate_secret: secretMode === 'generate',
        };
        if (secretMode === 'own' && !secret.trim()) {
          setFormError('Enter the signing secret, or let MediScan make one.');
          return;
        }
      }
      if (type === 'file_export') {
        if (format !== 'tally_prime_xml' && !outputDir.trim()) {
          setFormError('Enter a folder on the MediScan server, or use the desktop agent for a shop PC.');
          return;
        }
        if (outputDir) config.output_dir = outputDir;
        config.format = format;
        config.profile = profile;
      }
      const made = await createConnector(body);
      setShowForm(false);
      setUrl(''); setSecret(''); setOutputDir('');
      if (made.secret) setNewSecret(made.secret);
      await load();
      note(made.id, { text: 'Saved. Select Test to check the ERP answers.', ok: true });
    } catch (err) {
      setFormError(errorDetail(err, 'Could not create the connection.'));
    } finally {
      setSaving(false);
    }
  }

  async function remove(c: Connector) {
    if (!window.confirm(`Remove "${c.name}"? Nothing more will be sent to it. Documents already sent keep their receipts.`)) return;
    try {
      await deleteConnector(c.id);
      await load();
    } catch (err) {
      note(c.id, { text: errorDetail(err, 'Could not remove the connection.'), ok: false });
    }
  }

  async function toggle(c: Connector) {
    try {
      await updateConnector(c.id, { enabled: !c.enabled });
      await load();
    } catch (err) {
      note(c.id, { text: errorDetail(err, 'Could not change the connection.'), ok: false });
    }
  }

  async function rotate(c: Connector) {
    if (!window.confirm('Make a new signing secret? The ERP must be given the new secret before the next send; the old one stops working now.')) return;
    try {
      const r = await rotateConnectorSecret(c.id);
      if (r.secret) setNewSecret(r.secret);
      await load();
    } catch (err) {
      note(c.id, { text: errorDetail(err, 'Could not make a new secret.'), ok: false });
    }
  }

  async function runTest(c: Connector) {
    note(c.id, { text: 'Testing…', ok: true });
    try {
      const r = await testConnector(c.id);
      note(c.id, { text: r.message ?? `${r.status}${r.response_body ? ` — ${r.response_body}` : ''}`, ok: r.ok });
    } catch (err) {
      note(c.id, { text: errorDetail(err, 'The test could not run.'), ok: false });
    }
  }

  return (
    <>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 24 }}>
        <div>
          <h2 style={{ marginBottom: 4 }}>Connections</h2>
          <div className="text-muted">Where approved documents are sent: SohamERP, another ERP, or files.</div>
        </div>
        <button className="btn-primary" onClick={() => setShowForm((s) => !s)} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Plus size={16} /> Add connection
        </button>
      </div>

      {newSecret && <SecretOnce secret={newSecret} onDone={() => setNewSecret(null)} />}

      {showForm && (
        <form onSubmit={add} className="glass-card" style={{ marginBottom: 24 }}>
          <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 20 }}>
            <Link2 size={18} color="var(--primary-color)" /> New connection
          </h3>

          <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Type</label>
          <select className="input-field" style={{ marginBottom: 16 }} value={type} onChange={(e) => setType(e.target.value as ConnectorType)}>
            {(Object.keys(TYPE_LABEL) as ConnectorType[]).map((t) => (
              <option key={t} value={t}>{TYPE_LABEL[t]}</option>
            ))}
          </select>

          {type === 'webhook' && (
            <>
              <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>ERP</label>
              <select className="input-field" style={{ marginBottom: 16 }} value={erp} onChange={(e) => chooseErp(e.target.value as ErpOption['id'])}>
                {erps.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
              </select>
            </>
          )}

          <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Name</label>
          <input className="input-field" style={{ marginBottom: 16 }} value={name} onChange={(e) => setName(e.target.value)} required />

          {type === 'webhook' && (
            <>
              <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>ERP endpoint URL</label>
              <input className="input-field" style={{ marginBottom: 6 }} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://erp.example.com/integrations/mediscan/documents" required />
              <div className="text-muted" style={{ marginBottom: 16, fontSize: 13 }}>
                The HTTPS address the {erpChoice?.label ?? 'ERP'} team gives you. MediScan POSTs each approved document there.
                {options?.private_hosts_allowed ? ' This installation may also reach addresses on its own network.' : ''}
              </div>

              <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Signing secret</label>
              <select className="input-field" style={{ marginBottom: 12 }} value={secretMode} onChange={(e) => setSecretMode(e.target.value as typeof secretMode)}>
                <option value="generate">MediScan makes one (shown once, give it to the ERP team)</option>
                <option value="own">The ERP team gave me one</option>
                {!erpChoice?.requires_secret && <option value="none">No signature (not recommended)</option>}
              </select>
              {secretMode === 'own' && (
                <input className="input-field" style={{ marginBottom: 16 }} value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="Shared HMAC secret" />
              )}
            </>
          )}

          {type === 'file_export' && (
            <>
              <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Software profile</label>
              <select className="input-field" style={{ marginBottom: 16 }} value={profile} onChange={(e) => setProfile(e.target.value)}>
                {(options?.profiles ?? ['generic']).map((p) => (
                  <option key={p} value={p}>{PROFILE_LABEL[p] ?? p}</option>
                ))}
              </select>
              <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>Format</label>
              <select className="input-field" style={{ marginBottom: 16 }} value={format} onChange={(e) => setFormat(e.target.value)}>
                {(options?.formats ?? ['csv']).map((f) => (
                  <option key={f} value={f}>{FORMAT_LABEL[f] ?? f}</option>
                ))}
              </select>
              <label className="text-muted" style={{ display: 'block', marginBottom: 6 }}>MediScan server/shared output folder {format === 'tally_prime_xml' ? '(optional for manual download)' : '(required)'}</label>
              <input className="input-field" style={{ marginBottom: 8 }} value={outputDir} onChange={(e) => setOutputDir(e.target.value)} placeholder="/mnt/erp-import" />
              <div className="text-muted" style={{ marginBottom: 16, fontSize: 13 }}>A folder on your shop PC needs the desktop agent. Manual Tally XML download does not confirm import.</div>
            </>
          )}

          {type === 'desktop_agent' && (
            <div className="text-muted" style={{ marginBottom: 16 }}>
              After creating, a one-time pairing code is shown to pair the Windows agent.
            </div>
          )}

          {formError && <div style={{ marginBottom: 12, color: 'var(--danger)' }}>{formError}</div>}
          <button className="btn-primary" type="submit" disabled={saving}>{saving ? 'Saving…' : 'Create'}</button>
        </form>
      )}

      {loading ? (
        <div className="text-muted">Loading…</div>
      ) : loadError ? (
        <div className="glass-card" style={{ color: 'var(--danger)' }}>{loadError}</div>
      ) : connectors.length === 0 ? (
        <div className="glass-card text-muted">No connections yet. Add one to start sending approved documents.</div>
      ) : (
        connectors.map((c) => (
          <div key={c.id} className="glass-card" style={{ marginBottom: 16, opacity: c.enabled ? 1 : 0.75 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
              <div style={{ minWidth: 0 }}>
                <h3 style={{ marginBottom: 4 }}>{c.name}</h3>
                <div className="text-muted">
                  {erpLabel(c, erps)}{c.enabled ? '' : ' · disabled'}
                  {c.type === 'webhook' ? (c.has_secret ? ' · signed' : ' · unsigned') : ''}
                  {c.type === 'file_export' && c.config.profile ? ` · ${PROFILE_LABEL[String(c.config.profile)] ?? c.config.profile}` : ''}
                  {c.type === 'file_export' && c.config.format ? ` · ${FORMAT_LABEL[String(c.config.format)] ?? c.config.format}` : ''}
                </div>
                {c.type === 'webhook' && <div className="text-muted" style={{ marginTop: 4, wordBreak: 'break-all' }}>{String(c.config.url ?? '')}</div>}
                {c.type === 'desktop_agent' && <AgentState c={c} options={options} />}
                {c.type === 'desktop_agent' && c.config.pairing_code != null && (
                  <div style={{ marginTop: 8 }}>
                    Pairing code: <strong style={{ fontFamily: 'monospace', color: 'var(--primary-color)' }}>{String(c.config.pairing_code)}</strong>
                  </div>
                )}
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button className="btn-secondary" onClick={() => runTest(c)} title="Send a test message" style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
                  <Zap size={14} /> Test
                </button>
                <button className="btn-secondary" onClick={() => setEditing(editing === c.id ? null : c.id)} title="Edit" style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
                  <Pencil size={14} /> Edit
                </button>
                <button className="btn-secondary" onClick={() => setColumnsFor(columnsFor === c.id ? null : c.id)} title="Choose the columns it sends" style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
                  <Columns3 size={14} /> Columns
                </button>
                <button className="btn-secondary" onClick={() => toggle(c)} title={c.enabled ? 'Stop sending to it' : 'Start sending to it'} style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
                  <Power size={14} /> {c.enabled ? 'Disable' : 'Enable'}
                </button>
                {c.type === 'webhook' && (
                  <button className="btn-secondary" onClick={() => rotate(c)} title="Make a new signing secret" style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
                    <KeyRound size={14} /> New secret
                  </button>
                )}
                <button className="btn-danger" onClick={() => remove(c)} title="Remove" aria-label={`Remove ${c.name}`} style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
                  <Trash2 size={14} /> Remove
                </button>
              </div>
            </div>
            {editing === c.id && (
              <EditForm c={c} onCancel={() => setEditing(null)} onSaved={async () => { setEditing(null); await load(); note(c.id, { text: 'Saved.', ok: true }); }} />
            )}
            {columnsFor === c.id && (
              <ColumnEditor c={c} options={options} onCancel={() => setColumnsFor(null)}
                onSaved={async (text) => { setColumnsFor(null); await load(); note(c.id, { text, ok: true }); }} />
            )}
            {notes[c.id] && (
              <div style={{ marginTop: 12, fontSize: 14, color: notes[c.id].ok ? 'var(--success)' : 'var(--danger)' }}>{notes[c.id].text}</div>
            )}
          </div>
        ))
      )}
    </>
  );
}


/** A paired agent's release and when it last asked for bills. */
function AgentState({ c, options }: { c: Connector; options: ConnectorOptions | null }) {
  const version = c.config.agent_version ? String(c.config.agent_version) : null;
  const seen = c.config.last_seen_at ? new Date(String(c.config.last_seen_at)) : null;
  if (!c.config.paired) return null;
  const minutes = seen ? Math.max(0, Math.round((Date.now() - seen.getTime()) / 60000)) : null;
  const ago = minutes == null ? 'not seen yet'
    : minutes < 2 ? 'last seen just now'
      : minutes < 120 ? `last seen ${minutes} min ago`
        : `last seen ${seen!.toLocaleString()}`;
  const latest = options?.agent_latest_version;
  const behind = version != null && olderVersion(version, latest);
  return (
    <div className="text-muted" style={{ marginTop: 4, fontSize: 13 }}>
      {version ? `Agent ${version}` : 'Agent version unknown (older than 1.1)'} · {ago}
      {(behind || (!version && latest)) && (
        <span style={{ color: 'var(--warning)', marginLeft: 6 }}>
          · Update available: {latest}. On the shop PC run <code>agent --update</code>
          {options?.agent_download_url ? <>, or <a href={options.agent_download_url}>download it</a></> : null}.
        </span>
      )}
    </div>
  );
}
