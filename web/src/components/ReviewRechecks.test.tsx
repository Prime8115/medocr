import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import FieldTraining from './FieldTraining';
import ReviewRechecks from './ReviewRechecks';
import * as setup from '../api/partnerSetup';
import * as scans from '../api/scans';

vi.mock('../api/partnerSetup');
vi.mock('../api/scans', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/scans')>();
  return { ...real, listReviews: vi.fn(), getReview: vi.fn(), reviewPage: vi.fn(), completeReview: vi.fn() };
});

const value = (fieldId: number, name: string, v: string | null, fieldStatus: scans.ScanValue['fieldStatus'], confidence = 97): scans.ScanValue =>
  ({ fieldId, fieldName: name, name, value: v, confidence, mandatory: true, fieldStatus });
const review: scans.Review = { id: 881, wauid: 'WA-1', partner: 'Soham', environment: 'LIVE', business_type: 'Manufacturer', document: 'PurchaseInvoice',
  client_code: 'CMP001', level: 'FIELD', reason: 'Address missing', attempt_no: 2, pages: 1, requested_by: 'Ramesh', requested_at: '2026-12-25T10:44:00Z', waiting_minutes: 125 };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(scans.listReviews).mockResolvedValue([review]);
  vi.mocked(scans.reviewPage).mockResolvedValue({ page: 1, pages: 1, width: 10, height: 10, image: 'data:,' });
  vi.mocked(scans.getReview).mockResolvedValue({ ...review, threshold: 85, asked: [{ fieldId: 9, rowNo: 1, userValue: '08/28' }], result: {
    overallConfidence: 80, validations: [], header: [value(4, 'Supplier address', null, 'MISSING', 0)],
    details: [{ rowNo: 1, fields: [value(7, 'Product', 'PARACETAMOL', 'OK'), value(9, 'Expiry date', '08/27', 'LOW_CONFIDENCE', 71.4)] }] } });
});

describe('ReviewRechecks', () => {
  test('a reviewer sees what was asked and sends only what they changed', async () => {
    vi.mocked(scans.completeReview).mockResolvedValue();
    render(<ReviewRechecks />);
    expect(await screen.findByText('2 h 5 min')).toBeTruthy();
    fireEvent.click(screen.getByText('Check'));
    expect(await screen.findByText('Unsure (71.4%) · User asked · User says 08/28')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Supplier address'), { target: { value: '12, GIDC Estate' } });
    fireEvent.change(screen.getByLabelText('Expiry date, row 1'), { target: { value: '08/28' } });
    vi.mocked(scans.listReviews).mockResolvedValue([]);
    fireEvent.click(screen.getByText('Finish recheck'));
    await waitFor(() => expect(scans.completeReview).toHaveBeenCalledWith(881, {
      header: [{ field_id: 4, value: '12, GIDC Estate' }], details: [{ row_no: 1, fields: [{ field_id: 9, value: '08/28' }] }] }));
    expect(await screen.findByText('Nothing is waiting.')).toBeTruthy();
  });
});

describe('FieldTraining', () => {
  test('adds a sample with its right value', async () => {
    const training: setup.Training = { id: 5, document_id: 2, document: 'PurchaseInvoice', business_type: 'MFR', field_code: 'food_licence', status: 'TRAINING',
      returned: false, forced: false, accuracy: 72, target: 90, samples: 6, waiting: 0, enough: 10, message: 'Needs about 4 more sample(s)', labels: [] };
    vi.mocked(setup.listTrainings).mockResolvedValue([training]);
    vi.mocked(setup.listTrainingSamples).mockResolvedValue([{ id: 1, source: 'ADMIN_UPLOAD', file_name: 'a.pdf', scan_id: null, expected: 'GJ-1', found: null, correct: false, label: 'DL No', error: null, waiting: false }]);
    vi.mocked(setup.addTrainingSample).mockResolvedValue({} as setup.TrainingSample);
    render(<FieldTraining fields={[]} />);
    expect(await screen.findByText('Needs about 4 more sample(s)')).toBeTruthy();
    fireEvent.click(screen.getByText('Samples', { selector: 'button' }));
    expect(await screen.findByText('nothing')).toBeTruthy();
    const file = new File(['x'], 'b.pdf', { type: 'application/pdf' });
    fireEvent.change(screen.getByLabelText('Sample document'), { target: { files: [file] } });
    fireEvent.change(screen.getByLabelText('The right value, as printed'), { target: { value: 'GJ-AHD-123456' } });
    fireEvent.submit(screen.getByText('Add sample').closest('form')!);
    await waitFor(() => expect(setup.addTrainingSample).toHaveBeenCalledWith(5, file, ['GJ-AHD-123456']));
  });
});
