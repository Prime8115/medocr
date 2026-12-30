import { useCallback, useState } from 'react';

import { reason } from '../api/org';

/** The outcome of the last thing a screen did, in words. */
export interface Notice { text: string; ok: boolean }

/** Runs an action, says how it went, and reloads the screen when it worked. */
export function useRunner(reload: () => Promise<unknown>) {
  const [notice, setNotice] = useState<Notice | null>(null);
  const run = useCallback(async (action: () => Promise<unknown>, done: string): Promise<boolean> => {
    setNotice(null);
    try {
      await action();
      await reload();
      setNotice({ text: done, ok: true });
      return true;
    } catch (e) {
      setNotice({ text: reason(e, 'That did not work. Please try again.'), ok: false });
      return false;
    }
  }, [reload]);
  return { notice, setNotice, run };
}
