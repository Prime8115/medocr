import { api } from './client';

/** A key of the partner API (backend services/api_clients.py, docs/PARTNER_API.md). */
export interface ApiClient {
  id: number;
  client_id: string;
  environment: 'UAT' | 'LIVE';
  software_id: string;
  software: string;
  business_type: string | null;
  is_active: boolean;
  ips: { address: string; description: string | null }[];
  webhook_url: string | null;
  delivery_mode: DeliveryMode;
  expires_on: string | null;
  expired: boolean;
  locked: boolean;
  /** Until when the secret before the present one still works. */
  old_secret_until: string | null;
  last_used_at: string | null;
  last_used_ip: string | null;
  /** In the answer that makes them, and never again. */
  client_secret?: string;
  webhook_secret?: string;
}
export type DeliveryMode = 'WEBHOOK' | 'POLLING' | 'BOTH';
export interface KeyEvent { id: number; at: string; event: string; ip: string | null; reason: string | null }
export interface KeySettings {
  ips: { address: string; description: string | null }[];
  webhook_url: string | null;
  delivery_mode: DeliveryMode;
  expires_on: string | null;
}

const base = '/v1/partner/api-clients';

export async function listApiClients(): Promise<ApiClient[]> {
  return (await api.get(base)).data as ApiClient[];
}
export async function addApiClient(body: KeySettings & { software_id: string; environment: string }): Promise<ApiClient> {
  return (await api.post(base, body)).data as ApiClient;
}
export async function changeApiClient(id: number, body: Partial<KeySettings> & { is_active?: boolean }): Promise<ApiClient> {
  return (await api.patch(`${base}/${id}`, body)).data as ApiClient;
}
export async function regenerateApiClient(id: number, keepOld: boolean): Promise<ApiClient> {
  return (await api.post(`${base}/${id}/regenerate`, { keep_old: keepOld })).data as ApiClient;
}
export async function newWebhookSecret(id: number): Promise<ApiClient> {
  return (await api.post(`${base}/${id}/webhook-secret`)).data as ApiClient;
}
export async function apiClientLog(id: number): Promise<KeyEvent[]> {
  return (await api.get(`${base}/${id}/log`)).data as KeyEvent[];
}
