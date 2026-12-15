/**
 * When this workspace's corrections teach the reader about a supplier: as soon
 * as they are saved, or only once the bill is approved. A partner's clients
 * start with "after approval"; the owner can change it.
 */
import { useEffect, useState } from 'react';

import { getShop, setLearnAfterApproval } from '../api/auth';

export default function LearnAfterApproval() {
  const [on, setOn] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getShop()
      .then((s) => setOn(Boolean(s.learn_after_approval)))
      .catch(() => setError('Could not load this setting.'));
  }, []);

  async function toggle(next: boolean) {
    setError(null);
    try {
      setOn(await setLearnAfterApproval(next));
    } catch {
      setError('Only the shop owner can change this.');
    }
  }

  if (on === null && !error) return null;
  return (
    <div className="glass-card" style={{ marginTop: 24 }}>
      <h3 style={{ marginTop: 0 }}>Learn only from approved bills</h3>
      <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start', cursor: 'pointer' }}>
        <input type="checkbox" checked={Boolean(on)} onChange={(e) => toggle(e.target.checked)}
          aria-label="Learn only from approved bills" />
        <span>
          Corrections are always saved. With this on, they teach how a supplier's bills are read only once the
          bill is approved; with it off, as soon as they are saved.
        </span>
      </label>
      {error && <div style={{ color: 'var(--danger)', marginTop: 8 }}>{error}</div>}
    </div>
  );
}
