/** Number, rate and time formats for the analytics panels. */
export const PERIODS = [7, 30, 90, 365];

export const num = (n: number | null | undefined) => (n ?? 0).toLocaleString('en-IN');
export const pct = (r: number | null | undefined) => (r == null ? '—' : `${Math.round(r * 1000) / 10}%`);
export function compact(n: number): string {
  if (n >= 1e7) return `${(n / 1e7).toFixed(1)} Cr`;
  if (n >= 1e5) return `${(n / 1e5).toFixed(1)} L`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
}
export function minutes(m: number | null | undefined): string {
  if (m == null) return '—';
  if (m < 60) return `${Math.round(m)} min`;
  if (m < 60 * 48) return `${(m / 60).toFixed(1)} h`;
  return `${(m / 1440).toFixed(1)} days`;
}
export function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—';
}

const READER_LABEL: Record<string, string> = {
  pdf_parser: 'Free reader (PDF text)',
  tesseract: 'Free reader (scan)',
  gemini: 'AI reader',
  recorded: 'Recorded answer',
  mock: 'Test reader',
};
export const readerLabel = (k: string) => READER_LABEL[k] ?? `AI reader (${k})`;

