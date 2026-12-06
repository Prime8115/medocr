import { api } from './client';
import type { Delivery } from './documents';

export type ConnectorType = 'webhook' | 'file_export' | 'desktop_agent';

export interface Connector {
  id: string;
  type: ConnectorType;
  name: string;
  config: Record<string, unknown>;
  enabled: boolean;
  has_secret: boolean;
  created_at: string;
  /** Only in the response that created or rotated it. */
  secret?: string | null;
}

export interface ConnectorCreate {
  type: ConnectorType;
  name: string;
  config?: Record<string, unknown>;
  secret?: string;
  enabled?: boolean;
  generate_secret?: boolean;
}

export interface ErpOption {
  id: 'sohamerp' | 'other';
  label: string;
  requires_secret: boolean;
}

export interface ConnectorOptions {
  types: ConnectorType[];
  erps?: ErpOption[];
  formats: string[];
  profiles: string[];
  private_hosts_allowed?: boolean;
  /** Every field a column list may use (header fields repeat on each line). */
  fields?: ExportField[];
  /** Each ready-made profile's columns, to start a list from. */
  profile_columns?: Record<string, ExportColumn[]>;
  /** The desktop agent release shop PCs should run, and where to get it. */
  agent_latest_version?: string;
  agent_download_url?: string | null;
}

/** "1.10.2" -> [1, 10, 2], for comparing agent releases. */
export function versionParts(v: unknown): number[] {
  return (String(v ?? '').match(/\d+/g) ?? []).slice(0, 3).map(Number);
}

export function olderVersion(running: unknown, latest: unknown): boolean {
  const a = versionParts(running);
  const b = versionParts(latest);
  if (a.length === 0 || b.length === 0) return false;
  for (let i = 0; i < 3; i += 1) {
    if ((a[i] ?? 0) !== (b[i] ?? 0)) return (a[i] ?? 0) < (b[i] ?? 0);
  }
  return false;
}

export interface ExportField {
  key: string;
  label: string;
  level: 'header' | 'line';
}

/** One column of an export: its heading in the file, and the field it holds -
 * or "extra:<printed heading>" for a column MediScan has no name for. */
export interface ExportColumn {
  header: string;
  field: string;
}

export interface ExtraColumn {
  label: string;
  field: string;
  lines: number;
}

export async function getExtraColumns(): Promise<ExtraColumn[]> {
  const res = await api.get('/v1/connectors/extra-columns');
  return res.data as ExtraColumn[];
}

export async function getConnectorOptions(): Promise<ConnectorOptions> {
  const res = await api.get('/v1/connectors/options');
  return res.data as ConnectorOptions;
}

export async function listConnectors(): Promise<Connector[]> {
  const res = await api.get('/v1/connectors/');
  return res.data as Connector[];
}

export async function createConnector(body: ConnectorCreate): Promise<Connector> {
  const res = await api.post('/v1/connectors/', body);
  return res.data as Connector;
}

export async function updateConnector(id: string, body: Partial<ConnectorCreate>): Promise<Connector> {
  const res = await api.patch(`/v1/connectors/${id}`, body);
  return res.data as Connector;
}

export async function rotateConnectorSecret(id: string): Promise<Connector> {
  const res = await api.post(`/v1/connectors/${id}/secret`);
  return res.data as Connector;
}

/** The server's reason for a refused request, or a fallback. */
export function errorDetail(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}

export async function deleteConnector(id: string): Promise<void> {
  await api.delete(`/v1/connectors/${id}`);
}

export interface TestResult {
  status: string;
  ok: boolean;
  message?: string;
  response_code?: number | null;
  response_body?: string | null;
  attempts: number;
}

export async function testConnector(id: string): Promise<TestResult> {
  const res = await api.post(`/v1/connectors/${id}/test`);
  return res.data as TestResult;
}

export async function connectorDeliveries(id: string): Promise<Delivery[]> {
  const res = await api.get(`/v1/connectors/${id}/deliveries`);
  return res.data as Delivery[];
}
