import { describe, expect, test, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

import Settings from './Settings';
import * as connectorsApi from '../api/connectors';

vi.mock('../api/connectors');

const webhook: connectorsApi.Connector = {
  id: 'c1',
  type: 'webhook',
  name: 'My Hook',
  config: { url: 'https://example.com/hook', erp: 'sohamerp' },
  enabled: true,
  has_secret: true,
  created_at: '2026-07-27',
};

const options: connectorsApi.ConnectorOptions = {
  types: ['webhook', 'file_export', 'desktop_agent'],
  erps: [
    { id: 'sohamerp', label: 'SohamERP', requires_secret: true },
    { id: 'other', label: 'Other ERP or software (webhook)', requires_secret: false },
  ],
  formats: ['csv'],
  profiles: ['generic'],
};

beforeEach(() => {
  vi.mocked(connectorsApi.listConnectors).mockResolvedValue([webhook]);
  vi.mocked(connectorsApi.getConnectorOptions).mockResolvedValue(options);
  vi.mocked(connectorsApi.testConnector).mockResolvedValue({
    status: 'success', ok: true, attempts: 1, message: 'Connected. The ERP endpoint accepted the message (HTTP 200).',
  });
  vi.mocked(connectorsApi.createConnector).mockResolvedValue({ ...webhook, id: 'c2', name: 'SohamERP', secret: 'shown-once-secret' });
  vi.mocked(connectorsApi.deleteConnector).mockResolvedValue();
  vi.mocked(connectorsApi.errorDetail).mockImplementation((err, fallback) =>
    (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? fallback);
  vi.spyOn(window, 'confirm').mockReturnValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Settings connections', () => {
  test('lists existing connections with their ERP', async () => {
    render(<Settings />);
    expect(await screen.findByText('My Hook')).toBeInTheDocument();
    expect(screen.getByText(/SohamERP · signed/)).toBeInTheDocument();
  });

  test('Test shows what the ERP answered in plain words', async () => {
    render(<Settings />);
    await screen.findByText('My Hook');
    fireEvent.click(screen.getByText('Test'));
    await waitFor(() => expect(connectorsApi.testConnector).toHaveBeenCalledWith('c1'));
    expect(await screen.findByText(/Connected\. The ERP endpoint accepted/)).toBeInTheDocument();
  });

  test('a SohamERP connection is created with a generated secret, shown once', async () => {
    render(<Settings />);
    await screen.findByText('My Hook');
    fireEvent.click(screen.getByText(/add connection/i));
    fireEvent.change(screen.getByPlaceholderText(/erp\.example\.com/), { target: { value: 'https://erp.test/in' } });
    fireEvent.click(screen.getByText('Create'));
    await waitFor(() => expect(connectorsApi.createConnector).toHaveBeenCalledWith({
      type: 'webhook', name: 'SohamERP', config: { url: 'https://erp.test/in', erp: 'sohamerp' },
      secret: undefined, generate_secret: true,
    }));
    expect(await screen.findByText('shown-once-secret')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Done'));
    expect(screen.queryByText('shown-once-secret')).not.toBeInTheDocument();
  });

  test('a refused setup shows the server reason, not a role message', async () => {
    vi.mocked(connectorsApi.createConnector).mockRejectedValue({
      response: { data: { detail: '10.0.0.5 is a private network address.' } },
    });
    render(<Settings />);
    await screen.findByText('My Hook');
    fireEvent.click(screen.getByText(/add connection/i));
    fireEvent.change(screen.getByPlaceholderText(/erp\.example\.com/), { target: { value: 'http://10.0.0.5/in' } });
    fireEvent.click(screen.getByText('Create'));
    expect(await screen.findByText(/private network address/)).toBeInTheDocument();
  });

  test('Remove asks, removes, and reports a failure instead of doing nothing', async () => {
    render(<Settings />);
    await screen.findByText('My Hook');
    fireEvent.click(screen.getByLabelText('Remove My Hook'));
    await waitFor(() => expect(connectorsApi.deleteConnector).toHaveBeenCalledWith('c1'));

    vi.mocked(connectorsApi.deleteConnector).mockRejectedValue({ response: { data: { detail: 'Owner role required' } } });
    fireEvent.click(screen.getByLabelText('Remove My Hook'));
    expect(await screen.findByText('Owner role required')).toBeInTheDocument();
  });

  test('a connection can be disabled', async () => {
    vi.mocked(connectorsApi.updateConnector).mockResolvedValue({ ...webhook, enabled: false });
    render(<Settings />);
    await screen.findByText('My Hook');
    fireEvent.click(screen.getByText('Disable'));
    await waitFor(() => expect(connectorsApi.updateConnector).toHaveBeenCalledWith('c1', { enabled: false }));
  });
});
