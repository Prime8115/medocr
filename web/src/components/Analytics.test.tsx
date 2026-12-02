import { describe, expect, test, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import { ClientAnalytics, OrgAnalytics, PlatformAnalytics } from './Analytics';
import * as analyticsApi from '../api/analytics';
import type { Stats } from '../api/analytics';

vi.mock('../api/analytics');

function stats(documents: number, extra: Partial<Stats> = {}): Stats {
  return {
    documents, pages: documents, line_items: documents * 3,
    by_type: { invoice: documents }, by_status: { approved: documents }, by_reader: { pdf_parser: documents },
    free_reader_share: 1, read: documents, verified_on_arrival: documents, verified_rate: documents ? 1 : null,
    approved: documents, approval_rate: documents ? 1 : null, failed: 0, corrections: 0, corrected_documents: 0,
    deliveries: { total: 0, imported: 0, received: 0, file_written: 0, queued: 0, failed: 0 },
    ai: { documents: 0, calls: 0, tokens: 0, seconds: 0 }, reports: 0, active_users: 1,
    turnaround_minutes_median: 12, last_activity: '2026-12-01T10:00:00+00:00', ...extra,
  };
}

const licence = {
  id: 'o1', name: 'Alpha Hospitals', plan: 'growth', plan_label: 'Growth', seats_used: 3, seats_allowed: 10,
  workspaces_used: 2, workspaces_allowed: 5, valid_until: null, is_active: true, expired: false, over_limit: false,
};

const daily = [{ date: '2026-12-01', uploaded: 5, approved: 4, failed: 1 }, { date: '2026-12-02', uploaded: 2, approved: 2, failed: 0 }];

const orgReport: analyticsApi.OrgReport = {
  period: { from: '2026-11-03', to: '2026-12-02', days: 30 },
  org: licence,
  totals: { ...stats(7), daily },
  institutes: [{ id: 's1', name: 'Alpha North', stats: stats(5) }, { id: 's2', name: 'Alpha South', stats: stats(2) }],
};

beforeEach(() => {
  vi.mocked(analyticsApi.getPlatformAnalytics).mockResolvedValue({
    period: orgReport.period,
    totals: { ...stats(9), daily },
    clients: [
      { id: 'o1', kind: 'organisation', name: 'Alpha Hospitals', licence, workspaces: 2, stats: stats(7) },
      { id: 'o2', kind: 'organisation', name: 'Beta Pharmacy', licence: { ...licence, id: 'o2', name: 'Beta Pharmacy' }, workspaces: 1, stats: stats(2) },
    ],
    platform: { organisations: 2, active_organisations: 2, workspaces: 3, users: 5, clients_with_activity: 2 },
  });
  vi.mocked(analyticsApi.getClientAnalytics).mockResolvedValue(orgReport);
  vi.mocked(analyticsApi.getOrgAnalytics).mockResolvedValue(orgReport);
});

describe('Analytics', () => {
  test('the super admin sees overall numbers and every client, and drills into one', async () => {
    render(
      <MemoryRouter initialEntries={['/admin/analytics']}>
        <Routes>
          <Route path="/admin/analytics" element={<PlatformAnalytics />} />
          <Route path="/admin/analytics/:clientId" element={<ClientAnalytics />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText('Client-wise')).toBeInTheDocument();
    expect(screen.getByText('Alpha Hospitals')).toBeInTheDocument();
    expect(screen.getByText('Beta Pharmacy')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Alpha Hospitals'));
    expect(await screen.findByText('Institute-wise')).toBeInTheDocument();
    expect(analyticsApi.getClientAnalytics).toHaveBeenCalledWith('o1', { days: 30 });
    expect(screen.getByText('Alpha North')).toBeInTheDocument();
  });

  test('changing the period reloads', async () => {
    render(<MemoryRouter><PlatformAnalytics /></MemoryRouter>);
    await screen.findByText('Client-wise');
    fireEvent.click(screen.getByText('90 days'));
    await waitFor(() => expect(analyticsApi.getPlatformAnalytics).toHaveBeenLastCalledWith({ days: 90 }));
  });

  test('an organisation admin sees institute-wise numbers and the daily table', async () => {
    render(<MemoryRouter><OrgAnalytics /></MemoryRouter>);
    expect(await screen.findByText('Institute-wise')).toBeInTheDocument();
    expect(screen.getByText('Alpha South')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Show table'));
    expect(screen.getByText('2026-12-02')).toBeInTheDocument();
  });

  test('a refusal is shown, not a blank page', async () => {
    vi.mocked(analyticsApi.getOrgAnalytics).mockRejectedValue({ response: { data: { detail: 'Owner role required' } } });
    render(<MemoryRouter><OrgAnalytics /></MemoryRouter>);
    expect(await screen.findByText('Owner role required')).toBeInTheDocument();
  });
});
