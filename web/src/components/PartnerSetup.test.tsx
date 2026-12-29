import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import FieldMapping from './FieldMapping';
import PartnerSetup from './PartnerSetup';
import PartnerUsers from './PartnerUsers';
import * as setup from '../api/partnerSetup';

vi.mock('../api/partnerSetup');

const mfr = { id: 1, code: 'MFR', name: 'Manufacturer', is_active: true, documents: 1, software: 1 };
const purchase = { id: 2, code: 'PURCH_INV', name: 'PurchaseInvoice', business_type_id: 1, business_type: 'Manufacturer', business_type_code: 'MFR',
  confidence_threshold: 85, max_rechecks: 3, issued_by_client: false, is_active: true, fields: 2, mandatory_fields: 1 };
const field = (code: string, name: string, number: number, api_name: string, extra = {}) => ({
  id: code, code, name, number, api_name, field_type: 'detail' as const, data_type: 'string' as const, description: null, aliases: [], sample_values: [],
  default_requirement: 'optional' as const, enabled_by_default: true, is_builtin: true, is_active: true, partner_id: null, mapped: false, mandatory: false, sequence: null, ...extra });
const mapping = { document: purchase, fields: [
  field('description', 'Product', 7, 'ItemName', { mapped: true, mandatory: true, sequence: 1 }),
  field('expiry', 'Expiry date', 9, 'ExpDate', { mapped: true, sequence: 2 }), field('mrp', 'MRP', 17, 'MRP')] };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(setup.listBusinessTypes).mockResolvedValue([mfr]);
  vi.mocked(setup.listPartnerDocuments).mockResolvedValue([purchase]);
  vi.mocked(setup.getMapping).mockResolvedValue(mapping);
});

describe('PartnerSetup', () => {
  test('adds a document to a business type', async () => {
    vi.mocked(setup.addPartnerDocument).mockResolvedValue(purchase);
    render(<MemoryRouter><PartnerSetup /></MemoryRouter>);
    await screen.findByText('2 (1 mandatory)');
    fireEvent.change(screen.getByLabelText('Business type', { selector: 'select' }), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Document name'), { target: { value: 'GRN' } });
    fireEvent.change(screen.getByLabelText('Document code'), { target: { value: 'GRN' } });
    fireEvent.change(screen.getByLabelText('Confidence threshold %'), { target: { value: '80' } });
    fireEvent.click(screen.getByText('Add document'));
    await waitFor(() => expect(setup.addPartnerDocument).toHaveBeenCalledWith({ business_type_id: 1, code: 'GRN', name: 'GRN',
      confidence_threshold: 80, max_rechecks: 3, issued_by_client: false }));
    expect(await screen.findByText('GRN added. Now map its fields.')).toBeTruthy();
  });

  test('someone who only looks cannot change anything', async () => {
    render(<MemoryRouter><PartnerSetup admin={false} /></MemoryRouter>);
    await screen.findByText('2 (1 mandatory)');
    expect(screen.queryByText('Add document')).toBeNull();
    expect(screen.queryByText('Map fields')).toBeNull();
    expect((screen.getByLabelText('Threshold of PurchaseInvoice') as HTMLInputElement).matches(':disabled')).toBe(true);
  });
});

describe('FieldMapping', () => {
  test('saves the ticked fields in their order', async () => {
    vi.mocked(setup.saveMapping).mockResolvedValue(mapping);
    render(<MemoryRouter initialEntries={['/partner/documents/2/fields']}><Routes>
      <Route path="/partner/documents/:documentId/fields" element={<FieldMapping />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByLabelText('Use MRP'));
    fireEvent.click(screen.getByLabelText('MRP is mandatory'));
    fireEvent.click(screen.getByLabelText('Move Expiry date up'));
    fireEvent.click(screen.getByText('Save mapping'));
    await waitFor(() => expect(setup.saveMapping).toHaveBeenCalledWith(2, [{ code: 'expiry', mandatory: false },
      { code: 'description', mandatory: true }, { code: 'mrp', mandatory: true }]));
  });
});

describe('PartnerUsers', () => {
  test('adds a login and resets its password', async () => {
    const demo = { id: 'u1', name: 'Demo', email: 'demo@soham.example', mobile: null, role: 'user' as const, is_active: true,
      must_change_password: false, locked: false, portal_only: true, last_login_at: null };
    vi.mocked(setup.listPartnerUsers).mockResolvedValue([demo]);
    vi.mocked(setup.addPartnerUser).mockResolvedValue(demo);
    vi.mocked(setup.resetPartnerUserPassword).mockResolvedValue(demo);
    render(<PartnerUsers />);
    await screen.findByText('demo@soham.example');
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'New Person' } });
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@soham.example' } });
    fireEvent.change(screen.getByLabelText('Temporary password'), { target: { value: 'temporary-1' } });
    fireEvent.click(screen.getByText('Add user'));
    await waitFor(() => expect(setup.addPartnerUser).toHaveBeenCalledWith({ name: 'New Person', email: 'new@soham.example', mobile: null,
      role: 'user', password: 'temporary-1' }));
    fireEvent.click(await screen.findByText('Reset password'));
    fireEvent.change(screen.getByLabelText('Temporary password for this user'), { target: { value: 'temporary-2' } });
    fireEvent.click(screen.getByText('Set'));
    await waitFor(() => expect(setup.resetPartnerUserPassword).toHaveBeenCalledWith('u1', 'temporary-2'));
  });
});
