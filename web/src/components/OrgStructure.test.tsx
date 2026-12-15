import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import OrgStructure from './OrgStructure';
import * as orgApi from '../api/org';

vi.mock('../api/org', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/org')>();
  return { ...real, listCompanies: vi.fn(), addCompany: vi.fn(), changeCompany: vi.fn(), moveWorkspace: vi.fn(),
    listCustomers: vi.fn(), addCustomer: vi.fn(), changeCustomer: vi.fn() };
});

const companies = [{ id: 'c1', name: 'ABC Pharma Pvt. Ltd.', gstin: null, pan: null, address: null, is_active: true,
  locations: [{ id: 'w1', name: 'Ahmedabad', erp_ref: null, customers: 0 }] }];

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(orgApi.listCompanies).mockResolvedValue(companies);
  vi.mocked(orgApi.listCustomers).mockResolvedValue([]);
});

describe('OrgStructure', () => {
  test('an admin adds a company and a customer to a location', async () => {
    vi.mocked(orgApi.addCompany).mockResolvedValue({ ...companies[0], id: 'c2', name: 'ABC Healthcare Ltd.' });
    vi.mocked(orgApi.addCustomer).mockResolvedValue({ id: 'k1', location_id: 'w1', name: 'Shree Medical', code: null,
      gstin: null, mobile: null, email: null, address: null, is_active: true });
    render(<OrgStructure admin />);
    await screen.findByText('Ahmedabad');
    fireEvent.change(screen.getByLabelText('New company name'), { target: { value: 'ABC Healthcare Ltd.' } });
    fireEvent.click(screen.getByText('Add company'));
    await waitFor(() => expect(orgApi.addCompany).toHaveBeenCalledWith({ name: 'ABC Healthcare Ltd.', gstin: null }));

    fireEvent.click(screen.getByText(/0 customer/));
    await screen.findByText('No customers yet.');
    fireEvent.change(screen.getByLabelText('Customer name'), { target: { value: 'Shree Medical' } });
    fireEvent.click(screen.getByText('Add customer'));
    await waitFor(() => expect(orgApi.addCustomer).toHaveBeenCalledWith('w1', expect.objectContaining({ name: 'Shree Medical', gstin: null })));
  });

  test('a member sees the structure but cannot change it', async () => {
    render(<OrgStructure admin={false} />);
    await screen.findByText('Ahmedabad');
    expect(screen.queryByText('Add company')).toBeNull();
  });
});
