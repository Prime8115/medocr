import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { MemoryRouter } from 'react-router-dom';

import ClientStructure from './ClientStructure';
import * as partnerApi from '../api/partner';

vi.mock('../api/partner', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/partner')>();
  return { ...real, setClientSoftware: vi.fn(), addClientCompany: vi.fn(), addClientLocation: vi.fn() };
});

const products = [
  { id: 's1', code: 'PDISPLUS', name: 'PDIS Plus', description: null, is_active: true },
  { id: 's2', code: 'MRBUDDY', name: 'MRBuddy', description: null, is_active: true },
];
const client = {
  id: 'o1', name: 'ABC Pharma', plan: 'growth', plan_label: 'Growth', seats_used: 1, seats_allowed: 5,
  workspaces_used: 1, workspaces_allowed: 3, valid_until: null, is_active: true, expired: false, over_limit: false,
  workspaces: [{ id: 'w1', name: 'Ahmedabad', erp_ref: null, connected: false, company_id: 'c1' }],
  software_ids: ['s1'],
  companies: [{ id: 'c1', name: 'ABC Pharma Pvt. Ltd.', gstin: null, is_active: true }],
};

beforeEach(() => vi.resetAllMocks());

describe('ClientStructure', () => {
  test('ticking a product gives it to the client, with the ones it already uses', async () => {
    const run = vi.fn(async (action: () => Promise<unknown>) => { await action(); return true; });
    render(<MemoryRouter><ClientStructure client={client} products={products} run={run} /></MemoryRouter>);
    expect(screen.getByText('Ahmedabad')).toBeTruthy();
    expect(screen.getByText('Field settings').getAttribute('href')).toBe('/partner/clients/o1/software/s1/fields');
    fireEvent.click(screen.getByRole('checkbox', { name: /MRBuddy/ }));
    await waitFor(() => expect(partnerApi.setClientSoftware).toHaveBeenCalledWith('o1', ['s1', 's2']));
  });

  test('adds a location under the chosen company', async () => {
    const run = vi.fn(async (action: () => Promise<unknown>) => { await action(); return true; });
    render(<MemoryRouter><ClientStructure client={client} products={products} run={run} /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText('New location for ABC Pharma'), { target: { value: 'Surat' } });
    fireEvent.click(screen.getByText('Location'));
    await waitFor(() => expect(partnerApi.addClientLocation).toHaveBeenCalledWith('o1', { name: 'Surat', company_id: 'c1', erp_ref: null }));
  });
});
