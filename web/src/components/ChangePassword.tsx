import { useState } from 'react';

import { changePassword } from '../api/auth';
import { reason } from '../api/org';
import { useAuth } from '../auth/AuthContext';

/** First sign-in with a password someone else chose: set one's own. */
export default function ChangePassword() {
  const { refresh, signOut } = useAuth();
  const [form, setForm] = useState({ current: '', next: '', again: '' });
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (form.next !== form.again) return setError('The two new passwords differ.');
    try {
      await changePassword(form.current, form.next);
      await refresh();
    } catch (err) {
      setError(reason(err, 'Could not change the password.'));
    }
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', width: '100%', height: '100vh' }}>
      <form onSubmit={submit} className="glass-panel" style={{ padding: 40, width: 380, display: 'grid', gap: 14 }}>
        <h2 style={{ margin: 0 }}>Choose your password</h2>
        <div className="text-muted">You signed in with a temporary password. Set your own to continue.</div>
        <label>Temporary password<input className="input-field" type="password" autoComplete="current-password" required value={form.current} onChange={(e) => setForm({ ...form, current: e.target.value })} /></label>
        <label>New password<input className="input-field" type="password" autoComplete="new-password" minLength={8} required value={form.next} onChange={(e) => setForm({ ...form, next: e.target.value })} /></label>
        <label>New password again<input className="input-field" type="password" autoComplete="new-password" minLength={8} required value={form.again} onChange={(e) => setForm({ ...form, again: e.target.value })} /></label>
        {error && <div role="alert" style={{ color: 'var(--danger)', fontSize: 13 }}>{error}</div>}
        <button className="btn-primary" type="submit">Save password</button>
        <button className="btn-secondary" type="button" onClick={signOut}>Log out</button>
      </form>
    </div>
  );
}
