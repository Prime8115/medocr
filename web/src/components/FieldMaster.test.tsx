import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import FieldMaster from './FieldMaster';
import * as fieldsApi from '../api/fields';

vi.mock('../api/partnerSetup', () => ({ listBusinessTypes: () => Promise.resolve([]), listPartnerDocuments: () => Promise.resolve([]), listTrainings: () => Promise.resolve([]) }));
vi.mock('../api/fields', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/fields')>();
  return { ...real, listFields: vi.fn(), addField: vi.fn(), changeField: vi.fn() };
});

const invoiceNo = { id: 'f1', code: 'invoice_no', name: 'Invoice number', field_type: 'header' as const, data_type: 'string' as const,
  description: null, aliases: ['Bill No.'], sample_values: [], default_requirement: 'optional' as const,
  enabled_by_default: true, is_builtin: true, is_active: true, partner_id: null };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(fieldsApi.listFields).mockResolvedValue([invoiceNo]);
});

describe('FieldMaster', () => {
  test('adds a custom header field with its aliases', async () => {
    vi.mocked(fieldsApi.addField).mockResolvedValue({ ...invoiceNo, id: 'f2', code: 'purchase_order_number', is_builtin: false });
    render(<FieldMaster scope="platform" />);
    await screen.findByText('Invoice number');
    fireEvent.click(screen.getByText('Add field'));
    fireEvent.change(screen.getByLabelText('Field code'), { target: { value: 'purchase_order_number' } });
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Purchase Order Number' } });
    fireEvent.change(screen.getByLabelText(/Aliases/), { target: { value: 'PO No., P.O. Number' } });
    fireEvent.click(screen.getByText('Save field'));
    await waitFor(() => expect(fieldsApi.addField).toHaveBeenCalledWith('platform', expect.objectContaining({
      code: 'purchase_order_number', field_type: 'header', aliases: ['PO No.', 'P.O. Number'] })));
  });

  test('a partner cannot edit MediScan fields', async () => {
    render(<FieldMaster scope="partner" />);
    await screen.findByText('Invoice number');
    fireEvent.click(screen.getByText('Invoice number'));
    expect(screen.queryByText('Save Invoice number')).toBeNull();
  });
});
