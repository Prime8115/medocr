import type { Notice } from '../lib/useRunner';

export default function NoticeLine({ notice }: { notice: Notice | null }) {
  if (!notice) return null;
  return <div role="status" style={{ marginBottom: 12, color: notice.ok ? 'var(--success)' : 'var(--danger)' }}>{notice.text}</div>;
}
