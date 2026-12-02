import { api } from './client';

export interface DailyPoint {
  date: string;
  uploaded: number;
  approved: number;
  failed: number;
}

export interface Stats {
  documents: number;
  pages: number;
  line_items: number;
  by_type: Record<string, number>;
  by_status: Record<string, number>;
  by_reader: Record<string, number>;
  free_reader_share: number | null;
  read: number;
  verified_on_arrival: number;
  verified_rate: number | null;
  approved: number;
  approval_rate: number | null;
  failed: number;
  corrections: number;
  corrected_documents: number;
  deliveries: { total: number; imported: number; received: number; file_written: number; queued: number; failed: number };
  ai: { documents: number; calls: number; tokens: number; seconds: number };
  reports: number;
  active_users: number;
  turnaround_minutes_median: number | null;
  last_activity: string | null;
  daily?: DailyPoint[];
}

export interface Period { from: string; to: string; days: number }

export interface Licence {
  id: string; name: string; plan: string; plan_label: string;
  seats_used: number; seats_allowed: number; workspaces_used: number; workspaces_allowed: number;
  valid_until: string | null; is_active: boolean; expired: boolean; over_limit: boolean;
}

export interface ClientLine {
  id: string;
  kind: 'organisation' | 'workspace';
  name: string;
  licence: Licence | null;
  workspaces: number;
  stats: Stats;
}

export interface PlatformReport {
  period: Period;
  totals: Stats;
  clients: ClientLine[];
  platform: { organisations: number; active_organisations: number; workspaces: number; users: number; clients_with_activity: number };
}

export interface InstituteLine { id: string; name: string; stats: Stats }

export interface OrgReport {
  period: Period;
  org: Licence | null;
  totals: Stats;
  institutes: InstituteLine[];
}

export interface PeriodQuery { days?: number; from?: string; to?: string }

export async function getPlatformAnalytics(q: PeriodQuery): Promise<PlatformReport> {
  return (await api.get('/v1/platform/analytics', { params: q })).data as PlatformReport;
}

export async function getClientAnalytics(id: string, q: PeriodQuery): Promise<OrgReport> {
  return (await api.get(`/v1/platform/analytics/clients/${id}`, { params: q })).data as OrgReport;
}

export async function getOrgAnalytics(q: PeriodQuery): Promise<OrgReport> {
  return (await api.get('/v1/org/analytics', { params: q })).data as OrgReport;
}
