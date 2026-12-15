import { useState } from 'react';
import { KeyRound } from 'lucide-react';

import { changePassword } from '../api/auth';
import Connections from './Connections';
import LearnAfterApproval from './LearnAfterApproval';
import ShareCorrections from './ShareCorrections';
import ShopGstins from './ShopGstins';

export default function Settings() {
  // Change password
  const [curPw, setCurPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [pwMsg, setPwMsg] = useState<{ text: string; ok: boolean } | null>(null);

  async function submitPassword(e: React.FormEvent) {
    e.preventDefault();
    setPwMsg(null);
    try {
      await changePassword(curPw, newPw);
      setPwMsg({ text: 'Password changed.', ok: true });
      setCurPw(''); setNewPw('');
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setPwMsg({ text: typeof detail === 'string' ? detail : 'Could not change password', ok: false });
    }
  }

  return (
    <div style={{ maxWidth: 820 }}>
      <div style={{ marginBottom: 32 }}>
        <h1>Integration Settings</h1>
        <div className="text-muted">Your shop's GSTINs, shared corrections, and where approved documents are sent.</div>
      </div>

      <ShopGstins />
      <LearnAfterApproval />
      <ShareCorrections />
      <Connections />

      {/* Change password */}
      <form onSubmit={submitPassword} className="glass-card" style={{ marginTop: 32 }}>
        <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 20 }}>
          <KeyRound size={18} color="var(--primary-color)" /> Change password
        </h3>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
          <input className="input-field" style={{ flex: 1, minWidth: 200 }} type="password" placeholder="Current password" value={curPw} onChange={(e) => setCurPw(e.target.value)} autoComplete="current-password" required />
          <input className="input-field" style={{ flex: 1, minWidth: 200 }} type="password" placeholder="New password (min 8)" value={newPw} onChange={(e) => setNewPw(e.target.value)} autoComplete="new-password" required />
          <button className="btn-primary" type="submit">Update</button>
        </div>
        {pwMsg && <div style={{ marginTop: 12, color: pwMsg.ok ? 'var(--success)' : 'var(--danger)' }}>{pwMsg.text}</div>}
      </form>
    </div>
  );
}
