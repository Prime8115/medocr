import type { ScanStatus } from '../api/partnerDashboard';

/** A scan's status in words, and the group it is counted in. */
export const STATUS: Record<ScanStatus, { label: string; group: Group }> = {
  PROCESSING: { label: 'Processing', group: 'processing' },
  SUCCESS: { label: 'Success', group: 'success' },
  RECHECK_REQUIRED: { label: 'Recheck required', group: 'recheck' },
  RECHECK_IN_PROGRESS: { label: 'Recheck in progress', group: 'recheck' },
  RECHECKED: { label: 'Rechecked', group: 'success' },
  CONFIRMED: { label: 'Confirmed', group: 'success' },
  FAILED: { label: 'Failed', group: 'failed' },
};

export type Group = 'success' | 'recheck' | 'processing' | 'failed';
export const GROUPS: { key: Group; label: string; color: string }[] = [
  { key: 'success', label: 'Success', color: '#0aac23' },
  { key: 'recheck', label: 'Recheck', color: '#fbb315' },
  { key: 'failed', label: 'Failed', color: '#dc3c3d' },
  { key: 'processing', label: 'Processing', color: '#8a94a6' },
];
export const colorOf = (status: ScanStatus) => GROUPS.find((g) => g.key === STATUS[status].group)!.color;

export const FIELD_STATUS: Record<string, string> = {
  OK: 'OK', LOW_CONFIDENCE: 'Low confidence', MISSING: 'Missing', INVALID: 'Not valid', TRAINING: 'In training', CORRECTED: 'Corrected',
};
export const CORRECTED_BY: Record<string, string> = { AUTO_RECHECK: 'automatic recheck', MEDISCAN_REVIEW: 'MediScan review', PARTNER_CONFIRM: 'your user' };

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
/** The last n days, today included. */
export function lastDays(n: number): { from: string; to: string } {
  const from = new Date();
  from.setDate(from.getDate() - (n - 1));
  return { from: iso(from), to: iso(new Date()) };
}
export const shortTime = (at: string | null) => (at ? new Date(at).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—');
