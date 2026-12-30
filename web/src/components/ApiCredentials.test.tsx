import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import ApiCredentials from './ApiCredentials';
import * as partner from '../api/partner';
import * as keys from '../api/partnerKeys';

vi.mock('../api/partner');
vi.mock('../api/partnerKeys');

const live: keys.ApiClient = { id: 1, client_id: 'ms_soham_mfr_live', environment: 'LIVE', software_id: 's1', software: 'Soham Pharma ERP',
  business_type: 'MFR', is_active: true, ips: [{ address: '203.0.113.10', description: 'server 1' }], webhook_url: null, delivery_mode: 'POLLING',
  expires_on: null, expired: false, locked: false, old_secret_until: null, last_used_at: null, last_used_ip: null };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(keys.listApiClients).mockResolvedValue([live]);
  vi.mocked(keys.apiClientLog).mockResolvedValue([{ id: 1, at: '2026-12-25T09:00:00Z', event: 'TOKEN_ISSUED', ip: '203.0.113.10', reason: null }]);
  vi.mocked(partner.listSoftware).mockResolvedValue([
    { id: 's1', code: 'SOHAM_PHARMA_ERP', name: 'Soham Pharma ERP', description: null, is_active: true, business_type_id: 1 }]);
});

describe('ApiCredentials', () => {
  test('a new key shows its secrets once', async () => {
    vi.mocked(keys.addApiClient).mockResolvedValue({ ...live, client_secret: 'the-secret', webhook_secret: 'the-hook-secret' });
    render(<ApiCredentials />);
    await screen.findByText('ms_soham_mfr_live');
    fireEvent.change(screen.getByLabelText(/^Software/), { target: { value: 's1' } });
    fireEvent.change(screen.getByLabelText('Environment'), { target: { value: 'LIVE' } });
    fireEvent.change(screen.getByLabelText(/Allowed IP/), { target: { value: '203.0.113.10 server 1\n203.0.113.11' } });
    fireEvent.click(screen.getByText('Generate credentials'));
    await waitFor(() => expect(keys.addApiClient).toHaveBeenCalledWith({ software_id: 's1', environment: 'LIVE', delivery_mode: 'POLLING',
      webhook_url: null, expires_on: null, ips: [{ address: '203.0.113.10', description: 'server 1' }, { address: '203.0.113.11', description: null }] }));
    expect(await screen.findByText('the-secret')).toBeTruthy();
    fireEvent.click(screen.getByText('I have copied them'));
    expect(screen.queryByText('the-secret')).toBeNull();
  });

  test('a leaked secret is replaced at once, and a key disabled', async () => {
    vi.mocked(keys.regenerateApiClient).mockResolvedValue({ ...live, client_secret: 'next-secret' });
    vi.mocked(keys.changeApiClient).mockResolvedValue({ ...live, is_active: false });
    render(<ApiCredentials />);
    fireEvent.click(await screen.findByText('Manage'));
    expect(await screen.findByText(/token issued/)).toBeTruthy();
    fireEvent.click(screen.getByText('Secret leaked: replace it now'));
    await waitFor(() => expect(keys.regenerateApiClient).toHaveBeenCalledWith(1, false));
    expect(await screen.findByText('next-secret')).toBeTruthy();
    fireEvent.click(screen.getByText('Disable'));
    await waitFor(() => expect(keys.changeApiClient).toHaveBeenCalledWith(1, { is_active: false }));
  });
});
