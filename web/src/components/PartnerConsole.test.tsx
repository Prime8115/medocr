import { describe, expect, test, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import PartnerConsole from './PartnerConsole';
import * as partnerApi from '../api/partner';

vi.mock('../api/partnerSetup', () => ({ listBusinessTypes: () => Promise.resolve([]), listPartnerDocuments: () => Promise.resolve([]) }));
vi.mock('../api/partner', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/partner')>();
  return { ...real, getPartner: vi.fn(), listClients: vi.fn(), listSoftware: vi.fn().mockResolvedValue([]), partnerPlans: vi.fn(), partnerAnalytics: vi.fn(),
    setReceiver: vi.fn(), createClient: vi.fn(), setClientActive: vi.fn(), setErpRef: vi.fn(), connectClient: vi.fn() };
});

beforeEach(() => vi.resetAllMocks());

const partner = { id: 'p1', name: 'SohamERP', is_active: true, receiver_url: 'https://erp.example.com/in/{erp_ref}',
  profile: null, has_secret: true, clients: 1 };
const krush = {
  id: 'o1', name: 'Krush Pharma', plan: 'growth', plan_label: 'Growth', seats_used: 1, seats_allowed: 5,
  workspaces_used: 1, workspaces_allowed: 3, valid_until: null, is_active: true, expired: false, over_limit: false,
  admin_email: 'owner@krush.example.com',
  workspaces: [{ id: 'w1', name: 'Krush Pharma', erp_ref: 'SOHAM-42', connected: false }],
};

function setUp() {
  vi.mocked(partnerApi.listSoftware).mockResolvedValue([]);
  vi.mocked(partnerApi.getPartner).mockResolvedValue(partner);
  vi.mocked(partnerApi.listClients).mockResolvedValue([krush]);
  vi.mocked(partnerApi.partnerPlans).mockResolvedValue({ growth: { label: 'Growth', users: 5, workspaces: 3 } });
  vi.mocked(partnerApi.partnerAnalytics).mockResolvedValue({
    partner: { id: 'p1', name: 'SohamERP', clients: 1, workspaces: 1, clients_with_activity: 1 },
    totals: { documents: 12, pages: 14, approved: 9 },
    clients: [{ id: 'o1', name: 'Krush Pharma', workspaces: 1, stats: { documents: 12, pages: 14, approved: 9 } }],
  });
}

describe('PartnerConsole', () => {
  test('a partner sees its clients, their ERP client IDs and usage, and connects one', async () => {
    setUp();
    vi.mocked(partnerApi.connectClient).mockResolvedValue({ ...krush, workspaces: [{ ...krush.workspaces[0], connected: true }] });
    render(<PartnerConsole />);
    await screen.findByText('owner@krush.example.com');
    expect((screen.getByLabelText('ERP client ID of Krush Pharma') as HTMLInputElement).value).toBe('SOHAM-42');
    expect(screen.getByText('Not connected')).toBeTruthy();
    expect(screen.getAllByText('12').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText('Connect to ERP'));
    await waitFor(() => expect(partnerApi.connectClient).toHaveBeenCalledWith('o1'));
  });

  test('onboards a client with its ERP client ID', async () => {
    setUp();
    vi.mocked(partnerApi.createClient).mockResolvedValue(krush);
    render(<PartnerConsole />);
    await screen.findByText('owner@krush.example.com');
    fireEvent.click(screen.getByText('New client'));
    fireEvent.change(screen.getByLabelText('Client name'), { target: { value: 'Navkar Medical' } });
    fireEvent.change(screen.getByLabelText('ERP client ID'), { target: { value: 'SOHAM-77' } });
    fireEvent.change(screen.getByLabelText('Admin email'), { target: { value: 'head@navkar.example.com' } });
    fireEvent.change(screen.getByLabelText('Admin temporary password'), { target: { value: 'password123' } });
    fireEvent.click(screen.getByText('Onboard client'));
    await waitFor(() => expect(partnerApi.createClient).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Navkar Medical', erp_ref: 'SOHAM-77', admin_email: 'head@navkar.example.com', connect: true })));
  });

  test('a new signing secret is shown once', async () => {
    setUp();
    vi.mocked(partnerApi.setReceiver).mockResolvedValue({ ...partner, secret: 'shown-once-secret' });
    render(<PartnerConsole />);
    await screen.findByText('owner@krush.example.com');
    fireEvent.click(screen.getByText('New secret'));
    expect((await screen.findByTestId('partner-secret')).textContent).toBe('shown-once-secret');
    expect(partnerApi.setReceiver).toHaveBeenCalledWith({ url: partner.receiver_url, rotate_secret: true });
  });
});
