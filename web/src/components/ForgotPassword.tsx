import { useState } from 'react';

import { forgotPassword, resetPassword } from '../api/auth';
import { reason } from '../api/org';

/** A one-time code by email, then a new password. */
export default function ForgotPassword({ onDone }: { onDone: (message: string | null) => void }) {
  const [form, setForm] = useState({ login: '', code: '', password: '' });
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      if (!sent) {
        await forgotPassword(form.login.trim());
        setSent(true);
      } else {
        await resetPassword(form.login.trim(), form.code.trim(), form.password);
        onDone('Password changed. Sign in with it.');
      }
    } catch (err) {
      setError(reason(err, 'That did not work. Please try again.'));
    }
  }
  return (
    <form onSubmit={submit} className="glass-panel" style={{ padding: 40, width: 380, display: 'grid', gap: 14 }}>
      <h2 style={{ margin: 0 }}>Forgot password</h2>
      <label>Email or mobile<input className="input-field" required disabled={sent} value={form.login} onChange={(e) => setForm({ ...form, login: e.target.value })} /></label>
      {sent && <>
        <div className="text-muted">If this login exists, a code is on its way to its email. It works for 15 minutes.</div>
        <label>Code<input className="input-field" required inputMode="numeric" autoComplete="one-time-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} /></label>
        <label>New password<input className="input-field" type="password" required minLength={8} autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
      </>}
      {error && <div role="alert" style={{ color: 'var(--danger)', fontSize: 13 }}>{error}</div>}
      <button className="btn-primary" type="submit">{sent ? 'Set password' : 'Email me a code'}</button>
      <button className="btn-secondary" type="button" onClick={() => onDone(null)}>Back to sign in</button>
    </form>
  );
}
