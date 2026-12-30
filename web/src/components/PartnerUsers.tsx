/** The partner's own logins: admins change the setup, users only look. */
import { useCallback, useEffect, useState } from 'react';
import { UserCog, UserPlus } from 'lucide-react';

import { addPartnerUser, changePartnerUser, listPartnerUsers, resetPartnerUserPassword, type PartnerUser } from '../api/partnerSetup';
import { useRunner } from '../lib/useRunner';
import NoticeLine from './NoticeLine';

const BLANK = { name: '', email: '', mobile: '', role: 'user', password: '' };
const cell = { padding: '8px 8px' };

export default function PartnerUsers() {
  const [users, setUsers] = useState<PartnerUser[]>([]);
  const [form, setForm] = useState(BLANK);
  const [resetting, setResetting] = useState<{ id: string; password: string } | null>(null);
  const load = useCallback(async () => setUsers(await listPartnerUsers()), []);
  const { notice, setNotice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setNotice({ text: 'Could not load the users.', ok: false })); }, [load, setNotice]);

  const status = (u: PartnerUser) => (!u.is_active ? 'Inactive' : u.locked ? 'Locked for 15 minutes' : u.must_change_password ? 'Has a temporary password' : 'Active');
  return (
    <div>
      <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><UserCog size={24} /> Users</h1>
      <p className="text-muted" style={{ marginTop: -8 }}>
        People who sign in to this portal, by email or mobile number. An admin changes the setup; a user only sees the dashboard and documents.
      </p>
      <NoticeLine notice={notice} />
      <form className="glass-card" style={{ marginBottom: 16, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10, alignItems: 'end' }}
        onSubmit={async (e) => {
          e.preventDefault();
          const body = { ...form, name: form.name.trim(), email: form.email.trim(), mobile: form.mobile.trim() || null };
          if (await run(() => addPartnerUser(body), `${body.name} added. They choose their own password when they first sign in.`)) setForm(BLANK);
        }}>
        <label>Name<input className="field-input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label>Email<input className="field-input" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
        <label>Mobile (optional)<input className="field-input" type="tel" value={form.mobile} onChange={(e) => setForm({ ...form, mobile: e.target.value })} /></label>
        <label>Role<select className="field-input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
          <option value="user">User - looks only</option><option value="admin">Admin - changes the setup</option></select></label>
        <label>Temporary password<input className="field-input" type="password" required minLength={8} autoComplete="new-password" value={form.password}
          onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        <div><button className="btn-primary" type="submit"><UserPlus size={16} /> Add user</button></div>
      </form>
      <div className="glass-card" style={{ overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
          <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}>
            <th style={cell}>Name</th><th style={cell}>Email</th><th style={cell}>Mobile</th><th style={cell}>Role</th><th style={cell}>Status</th><th style={cell}>Last sign-in</th><th />
          </tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id} style={{ borderTop: '1px solid var(--border-glass)', opacity: u.is_active ? 1 : 0.55 }}>
                <td style={cell}>{u.name ?? '—'}</td><td style={cell}>{u.email}</td><td style={cell}>{u.mobile ?? '—'}</td>
                <td style={cell}><select className="field-input" aria-label={`Role of ${u.email}`} value={u.role}
                  onChange={(e) => run(() => changePartnerUser(u.id, { role: e.target.value }), `${u.email} is now ${e.target.value === 'admin' ? 'an admin' : 'a user'}.`)}>
                  <option value="admin">Admin</option><option value="user">User</option></select></td>
                <td style={cell}>{status(u)}</td>
                <td style={cell}>{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : 'Never'}</td>
                <td style={{ ...cell, textAlign: 'right', whiteSpace: 'nowrap' }}>
                  {u.portal_only && (resetting?.id === u.id ? (
                    <form style={{ display: 'flex', gap: 6 }} onSubmit={async (e) => {
                      e.preventDefault();
                      if (await run(() => resetPartnerUserPassword(u.id, resetting.password), `Give ${u.email} the temporary password.`)) setResetting(null);
                    }}>
                      <input className="field-input" type="password" autoComplete="new-password" minLength={8} required aria-label="Temporary password for this user"
                        value={resetting.password} onChange={(e) => setResetting({ id: u.id, password: e.target.value })} />
                      <button className="btn-primary" type="submit">Set</button>
                    </form>
                  ) : <>
                    <button className="btn-secondary" onClick={() => setResetting({ id: u.id, password: '' })}>Reset password</button>
                    <button className="btn-secondary" style={{ marginLeft: 6 }} onClick={() => run(() => changePartnerUser(u.id, { is_active: !u.is_active }), `${u.email} ${u.is_active ? 'deactivated' : 'activated'}.`)}>
                      {u.is_active ? 'Deactivate' : 'Activate'}</button>
                  </>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
