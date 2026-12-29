import { api } from './client';
import type { PageImage, ScanResult } from './scans';

/** The partner's dashboard of its scans (backend services/partner_dashboard.py, docs/PARTNER_API.md). */
export type ScanStatus = 'PROCESSING' | 'SUCCESS' | 'RECHECK_REQUIRED' | 'RECHECK_IN_PROGRESS' | 'RECHECKED' | 'CONFIRMED' | 'FAILED';

export interface DashboardFilters {
  from: string;
  to: string;
  environment: 'LIVE' | 'UAT';
  business_type_id?: string;
  document_id?: string;
  software_id?: string;
  client_code?: string;
  branch_code?: string;
  user_code?: string;
  status?: string;
  search?: string;
}

interface Buckets { uploaded: number; success: number; recheck: number; processing: number; failed: number }
export interface DayCount extends Buckets { date: string }
export interface Summary {
  from: string;
  to: string;
  totals: Buckets & { confirmed: number; recheck_required: number; recheck_in_progress: number; average_confidence: number | null };
  documents: (Buckets & { document_id: number; document: string; business_type: string; average_confidence: number | null; worst_field: string | null; worst_field_errors: number })[];
  daily: DayCount[];
}

export interface ScanLine {
  id: number;
  wauid: string;
  uploaded_at: string;
  environment: string;
  business_type: string;
  document: string;
  software: string;
  client_code: string;
  client: string | null;
  branch: string | null;
  user: string | null;
  reference_no: string | null;
  pages: number | null;
  status: ScanStatus;
  attempts: number;
  confidence: number | null;
  waiting_minutes: number;
}

export interface Webhook {
  id: number;
  scan_id: number;
  wauid: string;
  event: string;
  status: 'PENDING' | 'DELIVERED' | 'FAILED';
  attempts: number;
  http_status: number | null;
  error: string | null;
  next_try_at: string | null;
}

export interface Change { name?: string; fieldName: string; rowNo?: number; value: string | null; previousValue: string | null; correctedBy: string | null }
export interface ScanDetail extends ScanLine {
  result: ScanResult | null;
  result_attempt: number | null;
  error: string | null;
  history: {
    id: number; attempt_no: number; level: string; reason: string | null; status: string; by: string | null; at: string;
    completed_at: string | null; processed_by: string | null; asked: { name: string; row: number | null; user_value: string | null }[]; changes: Change[];
  }[];
  file: { name: string; type: string; bytes: number; sent: number } | null;
  info: { machine: string | null; financial_year: string | null; user_code: string | null; user_name: string | null; extra: Record<string, unknown> | null; api_key: string; request_ip: string | null };
  confirmed: { at: string; by: string | null; voucher_no: string | null } | null;
  fetched_at: string | null;
  webhooks: Webhook[];
}

export interface FieldReport {
  document: string;
  business_type: string;
  field: string;
  values: number;
  missing: number;
  low_confidence: number;
  invalid: number;
  corrected: number;
  right: number | null;
  training: string | null;
  training_accuracy: number | null;
}

export interface Options {
  business_types: { id: number; name: string }[];
  documents: { id: number; name: string; business_type_id: number; business_type: string }[];
  software: { id: string; name: string }[];
  clients: { code: string; name: string }[];
  branches: string[];
  users: { code: string; name: string | null }[];
}

export interface Deliveries { counts: { pending: number; delivered: number; failed: number }; webhooks: Webhook[]; unread: ScanLine[] }

const base = '/v1/partner/dashboard';
const clean = (f: DashboardFilters) => Object.fromEntries(Object.entries(f).filter(([, v]) => v));

export async function getSummary(f: DashboardFilters): Promise<Summary> {
  return (await api.get(`${base}/summary`, { params: clean(f) })).data as Summary;
}
export async function getOptions(): Promise<Options> {
  return (await api.get(`${base}/options`)).data as Options;
}
export async function listScans(f: DashboardFilters, page: number): Promise<{ total: number; page: number; page_size: number; scans: ScanLine[] }> {
  return (await api.get(`${base}/scans`, { params: { ...clean(f), page } })).data;
}
export async function getFieldReport(f: DashboardFilters): Promise<FieldReport[]> {
  return (await api.get(`${base}/fields`, { params: clean(f) })).data as FieldReport[];
}
export async function getOpenRechecks(environment: string): Promise<ScanLine[]> {
  return (await api.get(`${base}/rechecks`, { params: { environment } })).data as ScanLine[];
}
export async function getDeliveries(environment: string): Promise<Deliveries> {
  return (await api.get(`${base}/deliveries`, { params: { environment } })).data as Deliveries;
}
export async function retryDelivery(id: number): Promise<void> {
  await api.post(`${base}/deliveries/${id}/retry`);
}
export async function getScan(id: number): Promise<ScanDetail> {
  return (await api.get(`${base}/scans/${id}`)).data as ScanDetail;
}
export async function scanPage(id: number, page: number): Promise<PageImage> {
  return (await api.get(`${base}/scans/${id}/page`, { params: { page } })).data as PageImage;
}
export async function locateValue(id: number, fieldId: number, row: number | null): Promise<{ page: number; x: number; y: number; w: number; h: number } | null> {
  return (await api.get(`${base}/scans/${id}/locate`, { params: { field_id: fieldId, ...(row === null ? {} : { row }) }, timeout: 60000 })).data.box;
}

/** Fetch a file with the user's own sign-in, and hand it to the browser to save. */
async function save(path: string, params: Record<string, unknown>, name: string): Promise<void> {
  const blob = (await api.get(`${base}${path}`, { params, responseType: 'blob', timeout: 120000 })).data as Blob;
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}
export const saveList = (f: DashboardFilters, kind: 'csv' | 'xlsx') => save('/export', { ...clean(f), kind }, `mediscan-scans-${f.from}-to-${f.to}.${kind}`);
export const saveScan = (scan: ScanLine, kind: 'json' | 'xlsx') => save(`/scans/${scan.id}/export`, { kind }, `${scan.wauid}.${kind}`);
export const saveFile = (scan: ScanDetail) => save(`/scans/${scan.id}/file`, {}, scan.file?.name ?? scan.wauid);
