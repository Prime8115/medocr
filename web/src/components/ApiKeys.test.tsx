import { beforeEach, describe, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import ApiKeys from './ApiKeys';
import * as orgApi from '../api/org';

vi.mock('../api/org', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/org')>();
  return { ...real, listApiKeys: vi.fn(), createApiKey: vi.fn(), revokeApiKey: vi.fn() };
});

const workspaces = [{ id: 'w1', name: 'Vile Parle', member_count: 1 }, { id: 'w2', name: 'Andheri', member_count: 1 }];
const key = { id: 'k1', name: 'MRBuddy', prefix: 'msk_abcdefgh', workspace_id: 'w2', workspace_name: 'Andheri',
  created_at: null, last_used_at: null, revoked: false };

beforeEach(() => vi.resetAllMocks());

describe('ApiKeys', () => {
  test('makes a key for a workspace and shows it once', async () => {
    vi.mocked(orgApi.listApiKeys).mockResolvedValueOnce([]).mockResolvedValue([key]);
    vi.mocked(orgApi.createApiKey).mockResolvedValue({ ...key, key: 'msk_abcdefgh_SECRET' });
    render(<ApiKeys workspaces={workspaces} />);
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'MRBuddy' } });
    fireEvent.change(screen.getByLabelText('Workspace'), { target: { value: 'w2' } });
    fireEvent.click(screen.getByText('Make key'));
    await screen.findByText('msk_abcdefgh_SECRET');
    expect(orgApi.createApiKey).toHaveBeenCalledWith('MRBuddy', 'w2', undefined);
    expect(screen.getByText(/shown only once/)).toBeTruthy();
    await screen.findByText('Never');
    fireEvent.click(screen.getByText('Done'));
    expect(screen.queryByText('msk_abcdefgh_SECRET')).toBeNull();
  });

  test('revoking asks once more, then revokes', async () => {
    vi.mocked(orgApi.listApiKeys).mockResolvedValueOnce([key]).mockResolvedValue([]);
    vi.mocked(orgApi.revokeApiKey).mockResolvedValue();
    render(<ApiKeys workspaces={workspaces} />);
    fireEvent.click(await screen.findByText('Revoke'));
    fireEvent.click(screen.getByText('Revoke MRBuddy'));
    await waitFor(() => expect(orgApi.revokeApiKey).toHaveBeenCalledWith('k1'));
    await screen.findByText(/can no longer sign in/);
  });
});
