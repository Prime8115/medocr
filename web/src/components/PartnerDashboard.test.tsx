import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import PartnerDashboard from './PartnerDashboard';
import PartnerScan from './PartnerScan';
import * as dash from '../api/partnerDashboard';

vi.mock('../api/partnerDashboard');

const line: dash.ScanLine = { id: 50231, wauid: 'WA-MFR-CMP001-20261225-000123', uploaded_at: '2026-12-25T10:42:00+05:30', environment: 'LIVE', business_type: 'MFR',
  document: 'PurchaseInvoice', software: 'Soham Pharma ERP 5.2.1', client_code: 'CMP001', client: 'ABC Pharma Ltd.', branch: 'AHD01', user: 'Ramesh', reference_no: 'PI/981',
  pages: 2, status: 'RECHECK_REQUIRED', attempts: 1, confidence: 91.4, waiting_minutes: 61 };
const day = { date: '2026-12-25', uploaded: 3, success: 2, recheck: 1, processing: 0, failed: 0 };
const value = (fieldId: number, name: string, v: string | null, extra = {}) => ({ fieldId, fieldName: name, name, value: v, confidence: 97, mandatory: true, fieldStatus: 'OK' as const, ...extra });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(dash.getOptions).mockResolvedValue({ business_types: [{ id: 1, name: 'Manufacturer' }], documents: [], software: [], clients: [{ code: 'CMP001', name: 'ABC Pharma Ltd.' }], branches: [], users: [] });
  vi.mocked(dash.getSummary).mockResolvedValue({ from: '2026-12-25', to: '2026-12-25', daily: [day],
    totals: { ...day, confirmed: 1, recheck_required: 1, recheck_in_progress: 0, average_confidence: 94.2 },
    documents: [{ ...day, document_id: 2, document: 'PurchaseInvoice', business_type: 'Manufacturer', average_confidence: 92.8, worst_field: 'Expiry date', worst_field_errors: 4 }] });
  vi.mocked(dash.listScans).mockResolvedValue({ total: 1, page: 1, page_size: 50, scans: [line] });
  vi.mocked(dash.getOpenRechecks).mockResolvedValue([line]);
  vi.mocked(dash.getFieldReport).mockResolvedValue([]);
  vi.mocked(dash.scanPage).mockResolvedValue({ page: 1, pages: 2, width: 10, height: 10, image: 'data:,' });
});

describe('PartnerDashboard', () => {
  test('shows the numbers, narrows by client, and moves between its parts', async () => {
    vi.mocked(dash.getDeliveries).mockResolvedValue({ counts: { pending: 1, delivered: 5, failed: 0 }, unread: [], webhooks: [
      { id: 9, scan_id: 1, wauid: 'W', event: 'SCAN_COMPLETED', status: 'PENDING', attempts: 2, http_status: 503, error: 'Service Unavailable', next_try_at: null }] });
    vi.mocked(dash.retryDelivery).mockResolvedValue();
    render(<MemoryRouter><PartnerDashboard admin /></MemoryRouter>);
    expect(await screen.findByText('94.2%')).toBeTruthy();
    expect(screen.getByText('Expiry date (4)')).toBeTruthy();
    fireEvent.mouseEnter(screen.getAllByTestId('bar')[0]);
    expect(screen.getByRole('status').textContent).toContain('Recheck 1');
    fireEvent.change(await screen.findByLabelText('Client'), { target: { value: 'CMP001' } });
    await waitFor(() => expect(dash.listScans).toHaveBeenLastCalledWith(expect.objectContaining({ client_code: 'CMP001', environment: 'LIVE' }), 1));
    fireEvent.click(screen.getByText('Recheck queue'));
    expect(await screen.findByText('1 h 1 min')).toBeTruthy();
    fireEvent.click(screen.getByText('Result delivery'));
    fireEvent.click(await screen.findByText('Send again'));
    await waitFor(() => expect(dash.retryDelivery).toHaveBeenCalledWith(9));
  });
});

describe('PartnerScan', () => {
  test('points at a value on the page and tells its history', async () => {
    vi.mocked(dash.getScan).mockResolvedValue({ ...line, status: 'RECHECKED', result_attempt: 2, error: null, fetched_at: null, confirmed: null, webhooks: [], file: null,
      info: { machine: 'STORE-PC-02', financial_year: null, user_code: 'U045', user_name: 'Ramesh', extra: { partyCode: 'SUP0012' }, api_key: 'ms_soham_mfr_live', request_ip: '203.0.113.10' },
      result: { overallConfidence: 98, validations: [], header: [value(1, 'Supplier name', 'XYZ Pharma')],
        details: [{ rowNo: 1, fields: [value(9, 'Expiry date', '08/28', { fieldStatus: 'CORRECTED', previousValue: '08/27', correctedBy: 'MEDISCAN_REVIEW' })] }] },
      history: [{ id: 881, attempt_no: 2, level: 'FIELD', reason: 'Unclear', status: 'COMPLETED', by: 'Ramesh', at: '2026-12-25T10:44:00+05:30', completed_at: '2026-12-25T10:58:00+05:30', processed_by: 'MANUAL_REVIEW',
        asked: [{ name: 'Expiry date', row: 1, user_value: '08/28' }], changes: [{ fieldName: 'ExpDate', name: 'Expiry date', rowNo: 1, value: '08/28', previousValue: '08/27', correctedBy: 'MEDISCAN_REVIEW' }] }] });
    vi.mocked(dash.locateValue).mockResolvedValueOnce({ page: 2, x: 0.1, y: 0.2, w: 0.1, h: 0.02 }).mockResolvedValueOnce(null);
    render(<MemoryRouter initialEntries={['/partner/scans/50231']}><Routes><Route path="/partner/scans/:scanId" element={<PartnerScan />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByText('08/28'));
    expect(await screen.findByTestId('highlight')).toBeTruthy();
    expect(dash.locateValue).toHaveBeenCalledWith(50231, 9, 1);
    expect(dash.scanPage).toHaveBeenLastCalledWith(50231, 2);
    fireEvent.click(screen.getByText('XYZ Pharma'));
    expect(await screen.findByText('Its place on the page could not be found.')).toBeTruthy();
    fireEvent.click(screen.getByText('Recheck history (1)'));
    expect(screen.getByText(/08\/27 → 08\/28/)).toBeTruthy();
    fireEvent.click(screen.getByText('Software info'));
    expect(screen.getByText('SUP0012')).toBeTruthy();
  });
});
