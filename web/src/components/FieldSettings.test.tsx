import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import FieldSettings from './FieldSettings';
import * as fieldsApi from '../api/fields';

vi.mock('../api/fields', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/fields')>();
  return { ...real, getClientFields: vi.fn(), setClientFields: vi.fn(), clientFieldHistory: vi.fn(),
    getSoftwareFields: vi.fn(), setSoftwareFields: vi.fn(), softwareFieldHistory: vi.fn() };
});

const base = { id: 'f1', field_type: 'header' as const, data_type: 'string' as const, description: null, aliases: [],
  sample_values: [], default_requirement: 'optional' as const, enabled_by_default: true, is_builtin: true,
  is_active: true, partner_id: null, master: { enabled: true, requirement: 'optional' as const, source: 'master' as const } };
const gstin = { ...base, code: 'supplier_gstin', name: 'Supplier GSTIN', software: { enabled: true, requirement: 'optional' as const },
  default: { enabled: true, requirement: 'optional' as const, source: 'software' as const },
  client: { enabled: true, requirement: 'mandatory' as const },
  effective: { enabled: true, requirement: 'mandatory' as const, source: 'client' as const } };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(fieldsApi.getClientFields).mockResolvedValue({ client: { id: 'o1', name: 'ABC Pharma' },
    software: { id: 's1', code: 'PDISPLUS', name: 'PDIS Plus' }, fields: [gstin] });
  vi.mocked(fieldsApi.clientFieldHistory).mockResolvedValue([
    { at: '2026-12-15T10:00:00Z', scope: 'client', field_code: 'supplier_gstin', before: null,
      after: { enabled: true, requirement: 'mandatory' }, by: 'pratik@soham.example' }]);
  vi.mocked(fieldsApi.setClientFields).mockResolvedValue({ client: { id: 'o1', name: 'ABC Pharma' },
    software: { id: 's1', code: 'PDISPLUS', name: 'PDIS Plus' }, fields: [gstin] });
});

function show() {
  render(
    <MemoryRouter initialEntries={['/partner/clients/o1/software/s1/fields']}>
      <Routes><Route path="/partner/clients/:orgId/software/:softwareId/fields" element={<FieldSettings />} /></Routes>
    </MemoryRouter>,
  );
}

describe('FieldSettings for a client', () => {
  test('shows the software default, the override and the result, and resets', async () => {
    show();
    await screen.findByText('ABC Pharma · PDIS Plus');
    expect(screen.getByText(/by pratik@soham.example/)).toBeTruthy();
    expect((screen.getByLabelText('Setting of Supplier GSTIN') as HTMLSelectElement).value).toBe('mandatory');
    fireEvent.click(screen.getByText('Reset'));
    await waitFor(() => expect(fieldsApi.setClientFields).toHaveBeenCalledWith('o1', 's1', [{ code: 'supplier_gstin', reset: true }]));
  });

  test('disabling a field sends enabled false', async () => {
    show();
    await screen.findByText('ABC Pharma · PDIS Plus');
    fireEvent.change(screen.getByLabelText('Setting of Supplier GSTIN'), { target: { value: 'disabled' } });
    await waitFor(() => expect(fieldsApi.setClientFields).toHaveBeenCalledWith('o1', 's1',
      [{ code: 'supplier_gstin', enabled: false, requirement: null }]));
  });
});
