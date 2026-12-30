import { useEffect, useState, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut } from 'lucide-react';

import type { PageImage } from '../api/scans';

/** Where a value stands on a page, as shares of its width and height. */
export interface Box { page: number; x: number; y: number; w: number; h: number }

/** A document's pages, one at a time, with zoom and an outline round a value. */
export default function PageViewer({ load, box }: { load: (page: number) => Promise<PageImage>; box?: Box | null }) {
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [image, setImage] = useState<PageImage | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => { if (box) setPage(box.page); }, [box]);
  useEffect(() => {
    let current = true;
    setError(false);
    load(page).then((p) => { if (current) setImage(p); }).catch(() => { if (current) { setImage(null); setError(true); } });
    return () => { current = false; };
  }, [load, page]);

  const tool = (label: string, off: boolean, act: () => void, icon: ReactNode) => (
    <button type="button" className="btn-secondary" style={{ padding: 6 }} aria-label={label} disabled={off} onClick={act}>{icon}</button>
  );
  return (
    <div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 8 }}>
        {tool('Previous page', page <= 1, () => setPage(page - 1), <ChevronLeft size={16} />)}
        <span style={{ fontSize: 13 }}>Page {page}{image ? ` of ${image.pages}` : ''}</span>
        {tool('Next page', !image || page >= image.pages, () => setPage(page + 1), <ChevronRight size={16} />)}
        <span style={{ flex: 1 }} />
        {tool('Zoom out', zoom <= 1, () => setZoom(zoom - 0.5), <ZoomOut size={16} />)}
        {tool('Zoom in', zoom >= 4, () => setZoom(zoom + 0.5), <ZoomIn size={16} />)}
      </div>
      <div style={{ overflow: 'auto', maxHeight: '75vh', border: '1px solid var(--border-glass)', borderRadius: 8, background: '#fff' }}>
        {error ? <p role="alert" style={{ color: '#b91c1c', padding: 16 }}>This page could not be shown.</p> : image ? (
          <div style={{ position: 'relative', width: `${zoom * 100}%` }}>
            <img src={image.image} alt={`Page ${page} of the document`} style={{ display: 'block', width: '100%' }} />
            {box && box.page === page && <div data-testid="highlight" style={{ position: 'absolute', pointerEvents: 'none', borderRadius: 3,
              left: `${box.x * 100}%`, top: `${box.y * 100}%`, width: `${box.w * 100}%`, height: `${box.h * 100}%`,
              outline: '3px solid #f59e0b', background: 'rgba(245, 158, 11, 0.25)' }} />}
          </div>
        ) : <p style={{ color: '#475569', padding: 16 }}>Loading page…</p>}
      </div>
    </div>
  );
}
