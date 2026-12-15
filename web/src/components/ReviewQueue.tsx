import { useCallback, useEffect, useRef, useState } from 'react';
import { Search, RefreshCw, Upload } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { listDocuments, uploadDocument, type DocumentDto } from '../api/documents';

// Upload accepts what the Android app sends: PDFs and photos.
const ACCEPT = 'application/pdf,image/jpeg,image/png,image/webp,image/heic';
const READING = new Set(['queued', 'processing']);
import { documentTitle } from '../lib/payload';
import { confidencePercent } from '../lib/payload';
import ExtractionHealth from './ExtractionHealth';

const STATUS_FILTERS = [undefined, 'needs_review', 'approved', 'pushed', 'failed', 'cancelled'] as const;

export default function ReviewQueue() {
  const [docs, setDocs] = useState<DocumentDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState<string | undefined>(undefined);
  const navigate = useNavigate();
  const picker = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [notes, setNotes] = useState<{ text: string; ok: boolean }[]>([]);
  const [dragging, setDragging] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setDocs(await listDocuments(status ? { status } : undefined));
    } catch {
      setError('Could not load documents. Is the backend running?');
    } finally {
      setLoading(false);
    }
  }, [status]);

  useEffect(() => {
    load();
  }, [load]);

  // While a bill is being read, the queue refreshes itself.
  const reading = docs.some((d) => READING.has(d.status));
  useEffect(() => {
    if (!reading) return undefined;
    const timer = window.setInterval(() => {
      listDocuments(status ? { status } : undefined).then(setDocs).catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [reading, status]);

  async function upload(files: FileList | File[] | null) {
    const list = Array.from(files ?? []);
    if (list.length === 0) return;
    setUploading(true);
    const done: { text: string; ok: boolean }[] = [];
    for (const file of list) {
      try {
        const r = await uploadDocument(file);
        const made = r.document_ids?.length || 1;
        done.push({
          ok: true,
          text: r.duplicate
            ? `${file.name}: already uploaded - opened the earlier scan.`
            : `${file.name}: uploaded${made > 1 ? ` as ${made} bills` : ''}, reading now.${r.message ? ` ${r.message}` : ''}`,
        });
        if (list.length === 1 && r.duplicate) navigate(`/documents/${r.document_id}`);
      } catch (e) {
        const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
        done.push({ ok: false, text: `${file.name}: ${typeof detail === 'string' ? detail : 'could not be uploaded. Please try again.'}` });
      }
    }
    setNotes(done);
    setUploading(false);
    if (picker.current) picker.current.value = '';
    await load();
  }

  const q = query.trim().toLowerCase();
  // Searched by what the bill is called - supplier, invoice number - as well as its ID.
  const filtered = docs.filter((d) => {
    if (!q) return true;
    const { title, subtitle } = documentTitle(d);
    return [d.id, d.doc_type, title, subtitle].some((s) => s.toLowerCase().includes(q));
  });

  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => { e.preventDefault(); setDragging(false); void upload(e.dataTransfer.files); }}
      style={dragging ? { outline: '2px dashed var(--primary-color)', outlineOffset: 8, borderRadius: 12 } : undefined}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 32 }}>
        <div>
          <h1>Review Queue</h1>
          <div className="text-muted">Review and approve extracted documents before they sync.</div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input ref={picker} type="file" accept={ACCEPT} multiple hidden aria-label="Bill files"
            onChange={(e) => { void upload(e.target.files); }} />
          <button className="btn-primary" onClick={() => picker.current?.click()} disabled={uploading}
            style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Upload size={16} /> {uploading ? 'Uploading…' : 'Upload bills'}
          </button>
          <button className="btn-secondary" onClick={load} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <RefreshCw size={16} /> Refresh
          </button>
        </div>
      </div>
      <div className="text-muted" style={{ fontSize: 13, marginTop: -24, marginBottom: 16 }}>
        PDF or photo of a supplier bill - or drop files anywhere on this page.
      </div>
      {notes.length > 0 && (
        <div role="status" style={{ marginBottom: 16 }}>
          {notes.map((n) => (
            <div key={n.text} style={{ color: n.ok ? 'var(--success)' : 'var(--danger)', fontSize: 14 }}>{n.text}</div>
          ))}
        </div>
      )}

      <ExtractionHealth />

      <div style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
        {STATUS_FILTERS.map((f) => (
          <button
            key={f ?? 'all'}
            className={status === f ? 'btn-primary' : 'btn-secondary'}
            style={{ padding: '6px 14px', fontSize: 13 }}
            onClick={() => setStatus(f)}
          >
            {f ? f.replace('_', ' ') : 'All'}
          </button>
        ))}
      </div>

      <div className="glass-card" style={{ padding: 0 }}>
        <div style={{ padding: '16px 24px', borderBottom: '1px solid var(--border-glass)', display: 'flex', alignItems: 'center', gap: 16 }}>
          <Search size={18} className="text-muted" />
          <input
            type="text"
            placeholder="Search by document ID or type…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ background: 'transparent', border: 'none', color: 'white', outline: 'none', flex: 1, fontSize: 15 }}
          />
        </div>

        {error ? (
          <div style={{ padding: 24, color: 'var(--danger)' }}>{error}</div>
        ) : loading ? (
          <div style={{ padding: 24 }} className="text-muted">Loading…</div>
        ) : filtered.length === 0 ? (
          <div style={{ padding: 24 }} className="text-muted">No documents yet.</div>
        ) : (
          <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid var(--border-glass)', color: 'var(--text-secondary)' }}>
                <th style={{ padding: '16px 24px', fontWeight: 500 }}>Document</th>
                <th style={{ padding: '16px 24px', fontWeight: 500 }}>Type</th>
                <th style={{ padding: '16px 24px', fontWeight: 500 }}>Confidence</th>
                <th style={{ padding: '16px 24px', fontWeight: 500 }}>Status</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((doc) => (
                <tr
                  key={doc.id}
                  className="data-row"
                  onClick={() => navigate(`/documents/${doc.id}`)}
                  style={{ borderBottom: '1px solid var(--border-glass)' }}
                >
                  <td style={{ padding: '16px 24px' }}>
                    <div style={{ fontWeight: 500 }}>{documentTitle(doc).title}</div>
                    <div className="text-muted" style={{ fontSize: 13 }}>{documentTitle(doc).subtitle}</div>
                  </td>
                  <td style={{ padding: '16px 24px', textTransform: 'capitalize' }}>{doc.doc_type}</td>
                  <td style={{ padding: '16px 24px' }}>
                    <ConfidenceBar value={doc.overall_confidence ?? null} />
                  </td>
                  <td style={{ padding: '16px 24px' }}>
                    <span className={`badge badge-${doc.status}`}>{doc.status.replace('_', ' ')}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function ConfidenceBar({ value }: { value: number | null }) {
  if (value == null) return <span className="text-muted">—</span>;
  const color = value > 0.85 ? 'var(--success)' : value > 0.6 ? 'var(--warning)' : 'var(--danger)';
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div style={{ width: 60, height: 6, background: 'rgba(255,255,255,0.1)', borderRadius: 3, overflow: 'hidden' }}>
        <div style={{ width: `${value * 100}%`, height: '100%', background: color }} />
      </div>
      <span className="text-muted" style={{ fontSize: 12 }}>{confidencePercent(value)}</span>
    </div>
  );
}
