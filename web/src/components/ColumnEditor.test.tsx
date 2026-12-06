import { describe, expect, test, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import ColumnEditor from './ColumnEditor';
import * as connectorsApi from '../api/connectors';

vi.mock('../api/connectors', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/connectors')>();
  return { ...real, getExtraColumns: vi.fn(), updateConnector: vi.fn() };
});

const options: connectorsApi.ConnectorOptions = {
  types: ['file_export'], formats: ['csv'], profiles: ['generic', 'marg'],
  fields: [
    { key: 'supplier', label: 'Supplier name', level: 'header' },
    { key: 'invoice_no', label: 'Invoice no', level: 'header' },
    { key: 'description', label: 'Product', level: 'line' },
    { key: 'quantity', label: 'Quantity', level: 'line' },
  ],
  profile_columns: { marg: [{ header: 'Item Name', field: 'description' }, { header: 'Qty', field: 'quantity' }] },
};
const conn: connectorsApi.Connector = {
  id: 'c1', type: 'file_export', name: 'Client B', config: { profile: 'marg' }, enabled: true,
  has_secret: false, created_at: '2026-12-06',
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(connectorsApi.getExtraColumns).mockResolvedValue([{ label: 'Q.Dis.', field: 'extra:Q.Dis.', lines: 4 }]);
  vi.mocked(connectorsApi.updateConnector).mockResolvedValue(conn);
});

describe('ColumnEditor', () => {
  test('starts from the profile, and saves a list with a renamed, reordered and extra column', async () => {
    const saved = vi.fn();
    render(<ColumnEditor c={conn} options={options} onCancel={vi.fn()} onSaved={saved} />);
    expect((screen.getByLabelText('Heading of column 1') as HTMLInputElement).value).toBe('Item Name');
    expect(screen.getByText(/Starting from the marg profile/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText('Heading of column 2'), { target: { value: 'Pcs' } });
    fireEvent.click(screen.getByLabelText('Move column 2 up'));
    fireEvent.click(screen.getByText('Add column'));
    await screen.findAllByText('Q.Dis. (on 4 lines)');
    fireEvent.change(screen.getByLabelText('Field of column 3'), { target: { value: 'extra:Q.Dis.' } });
    fireEvent.click(screen.getByText('Save columns'));

    await waitFor(() => expect(connectorsApi.updateConnector).toHaveBeenCalledWith('c1', { config: { columns: [
      { header: 'Pcs', field: 'quantity' },
      { header: 'Item Name', field: 'description' },
      { header: 'Q.Dis.', field: 'extra:Q.Dis.' },
    ] } }));
    expect(saved).toHaveBeenCalledWith('Columns saved.');
  });

  test("a refused list says why; an own list can go back to the profile's", async () => {
    vi.mocked(connectorsApi.updateConnector)
      .mockRejectedValueOnce({ response: { data: { detail: 'The heading "Qty" is used twice.' } } })
      .mockResolvedValueOnce(conn);
    const own = { ...conn, config: { profile: 'marg', columns: [{ header: 'Qty', field: 'quantity' }] } };
    const saved = vi.fn();
    render(<ColumnEditor c={own} options={options} onCancel={vi.fn()} onSaved={saved} />);
    expect(screen.getByText(/Its own list/)).toBeTruthy();
    fireEvent.click(screen.getByText('Save columns'));
    expect((await screen.findByRole('alert')).textContent).toBe('The heading "Qty" is used twice.');
    fireEvent.click(screen.getByText("Use the profile's columns"));
    await waitFor(() => expect(connectorsApi.updateConnector).toHaveBeenLastCalledWith('c1', { config: { columns: [] } }));
    expect(saved).toHaveBeenCalledWith("Back to the marg profile's columns.");
  });
});

describe('agent releases', () => {
  test('an agent behind the published release is told so', () => {
    expect(connectorsApi.olderVersion('1.0.9', '1.1.0')).toBe(true);
    expect(connectorsApi.olderVersion('1.10.0', '1.9.3')).toBe(false);
    expect(connectorsApi.olderVersion('1.1.0', '1.1.0')).toBe(false);
    expect(connectorsApi.olderVersion(undefined, '1.1.0')).toBe(false);
  });
});
