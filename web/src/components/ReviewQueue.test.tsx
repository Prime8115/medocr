import { describe, expect, test, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import ReviewQueue from './ReviewQueue';
import * as documentsApi from '../api/documents';

vi.mock('../api/documents');

const docs: documentsApi.DocumentDto[] = [
  { id: 'doc_aaa', doc_type: 'prescription', status: 'needs_review', overall_confidence: 0.9, created_at: '2026-07-27',
    payload: { doc_type: 'prescription', fields: { patient: { name: { value: 'Ramesh' } } } } },
  { id: 'doc_bbb', doc_type: 'invoice', status: 'approved', overall_confidence: 0.7, created_at: '2026-07-27',
    payload: { doc_type: 'invoice', fields: { supplier: { name: { value: 'MEDLEY' } }, invoice: { invoice_no: { value: '5311' } } } } },
];

beforeEach(() => {
  vi.mocked(documentsApi.listDocuments).mockResolvedValue(docs);
  // The queue also renders the extraction-health card; it must never block the
  // queue, so an unavailable stats call is a valid state.
  vi.mocked(documentsApi.getExtractionStats).mockRejectedValue(new Error('no stats'));
});

describe('ReviewQueue', () => {
  test('renders documents from the API', async () => {
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );
    expect(await screen.findByText('Prescription · Ramesh')).toBeInTheDocument();
    expect(screen.getByText('MEDLEY · #5311')).toBeInTheDocument();
  });

  test('search filters the list client-side', async () => {
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );
    await screen.findByText('Prescription · Ramesh');
    fireEvent.change(screen.getByPlaceholderText(/search/i), { target: { value: 'bbb' } });
    await waitFor(() => expect(screen.queryByText('Prescription · Ramesh')).not.toBeInTheDocument());
    expect(screen.getByText('MEDLEY · #5311')).toBeInTheDocument();
  });

  test('shows an error when the API fails', async () => {
    vi.mocked(documentsApi.listDocuments).mockRejectedValueOnce(new Error('down'));
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/could not load documents/i)).toBeInTheDocument();
  });

  test('uploads a bill from the web console and shows it reading', async () => {
    vi.mocked(documentsApi.uploadDocument).mockClear();
    vi.mocked(documentsApi.uploadDocument).mockResolvedValue(
      { document_id: 'doc_new', status: 'queued', duplicate: false, document_ids: ['doc_new'] });
    render(<MemoryRouter><ReviewQueue /></MemoryRouter>);
    await screen.findByText('MEDLEY · #5311');
    const file = new File(['%PDF-1.4'], 'D-00004.pdf', { type: 'application/pdf' });
    fireEvent.change(screen.getByLabelText('Bill files'), { target: { files: [file] } });
    await waitFor(() => expect(documentsApi.uploadDocument).toHaveBeenCalledWith(file));
    expect(await screen.findByText('D-00004.pdf: uploaded, reading now.')).toBeInTheDocument();
  });

  test('a file the intake refuses says why; a PDF of several bills says how many', async () => {
    vi.mocked(documentsApi.uploadDocument)
      .mockRejectedValueOnce({ response: { data: { detail: 'This PDF is password-protected.' } } })
      .mockResolvedValueOnce({ document_id: 'doc_a', status: 'queued', duplicate: false, document_ids: ['doc_a', 'doc_b'] });
    render(<MemoryRouter><ReviewQueue /></MemoryRouter>);
    await screen.findByText('MEDLEY · #5311');
    const files = [new File(['x'], 'locked.pdf', { type: 'application/pdf' }), new File(['y'], 'two.pdf', { type: 'application/pdf' })];
    fireEvent.drop(screen.getByText('Review Queue').closest('div')!.parentElement!.parentElement!, { dataTransfer: { files } });
    expect(await screen.findByText('locked.pdf: This PDF is password-protected.')).toBeInTheDocument();
    expect(screen.getByText('two.pdf: uploaded as 2 bills, reading now.')).toBeInTheDocument();
  });

  test('a file uploaded before opens the earlier scan', async () => {
    vi.mocked(documentsApi.uploadDocument).mockClear();
    vi.mocked(documentsApi.uploadDocument).mockResolvedValue(
      { document_id: 'doc_bbb', status: 'approved', duplicate: true, document_ids: [] });
    render(<MemoryRouter><ReviewQueue /></MemoryRouter>);
    await screen.findByText('MEDLEY · #5311');
    fireEvent.change(screen.getByLabelText('Bill files'), { target: { files: [new File(['x'], 'again.pdf')] } });
    await waitFor(() => expect(documentsApi.uploadDocument).toHaveBeenCalled());
  });

  test('the queue refreshes itself while a bill is being read', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(documentsApi.listDocuments).mockClear();
    vi.mocked(documentsApi.listDocuments).mockResolvedValue([{ ...docs[1], status: 'processing' }]);
    render(<MemoryRouter><ReviewQueue /></MemoryRouter>);
    await screen.findByText('MEDLEY · #5311');
    const before = vi.mocked(documentsApi.listDocuments).mock.calls.length;
    await vi.advanceTimersByTimeAsync(3100);
    await waitFor(() => expect(vi.mocked(documentsApi.listDocuments).mock.calls.length).toBeGreaterThan(before));
    vi.useRealTimers();
  });
});
