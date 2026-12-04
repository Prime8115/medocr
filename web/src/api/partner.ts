import { api } from './client';
import type { OrgSummary, Plan } from './org';

/** An ERP partner as its admin sees it (GET /v1/partner, docs/PARTNER_TIER.md). */
export interface PartnerSummary {
  id: string;
  name: string;
  is_active: boolean;
  /** The partner's ERP receiver; may carry {erp_ref} and {workspace_id}. */
  receiver_url: string | null;
  profile: string | null;
  has_secret: boolean;
  clients: number;
  /** Shown once, when a signing secret is made or rotated. */
  secret?: string | null;
  connections_updated?: number;
}

export interface ClientWorkspace {
  id: string;
  name: string;
  /** The ERP's own ID for this client workspace. */
  erp_ref: string | null;
  connected: boolean;
}

/** One client organisation: its licence and workspaces - never its bills. */
export interface PartnerClient extends OrgSummary {
  workspaces: ClientWorkspace[];
}

export interface PartnerAnalytics {
  partner: { id: string; name: string; clients: number; workspaces: number; clients_with_activity: number };
  totals: { documents: number; pages: number; approved: number };
  clients: { id: string; name: string; workspaces: number; stats: { documents: number; pages: number; approved: number } }[];
}

export async function getPartner(): Promise<PartnerSummary> {
  return (await api.get('/v1/partner')).data as PartnerSummary;
}

export async function partnerPlans(): Promise<Record<string, Plan>> {
  return (await api.get('/v1/partner/plans')).data as Record<string, Plan>;
}

export async function setReceiver(body: { url: string; profile?: string | null; erp?: string | null; rotate_secret?: boolean }): Promise<PartnerSummary> {
  return (await api.put('/v1/partner/receiver', body)).data as PartnerSummary;
}

export async function listClients(): Promise<PartnerClient[]> {
  return (await api.get('/v1/partner/clients')).data as PartnerClient[];
}

export async function createClient(body: {
  name: string; plan: string; workspace_name?: string; erp_ref?: string | null;
  admin_email: string; admin_password: string; connect?: boolean;
}): Promise<PartnerClient> {
  return (await api.post('/v1/partner/clients', body)).data as PartnerClient;
}

export async function setClientActive(orgId: string, isActive: boolean): Promise<PartnerClient> {
  return (await api.patch(`/v1/partner/clients/${orgId}`, { is_active: isActive })).data as PartnerClient;
}

export async function setErpRef(orgId: string, workspaceId: string, erpRef: string): Promise<PartnerClient> {
  return (await api.patch(`/v1/partner/clients/${orgId}/workspaces/${workspaceId}`, { erp_ref: erpRef })).data as PartnerClient;
}

export async function connectClient(orgId: string): Promise<PartnerClient> {
  return (await api.post(`/v1/partner/clients/${orgId}/connect`)).data as PartnerClient;
}

export async function partnerAnalytics(days = 30): Promise<PartnerAnalytics> {
  return (await api.get('/v1/partner/analytics', { params: { days } })).data as PartnerAnalytics;
}

// --- platform admin ---------------------------------------------------------------

export interface PlatformPartner extends PartnerSummary {
  admins: { id: string; email: string }[];
}

export async function listPartners(): Promise<PlatformPartner[]> {
  return (await api.get('/v1/platform/partners')).data as PlatformPartner[];
}

export async function createPartner(name: string): Promise<PlatformPartner> {
  return (await api.post('/v1/platform/partners', { name })).data as PlatformPartner;
}

export async function changePartner(id: string, body: { name?: string; is_active?: boolean }): Promise<PlatformPartner> {
  return (await api.patch(`/v1/platform/partners/${id}`, body)).data as PlatformPartner;
}

export async function grantPartnerAdmin(id: string, email: string): Promise<PlatformPartner> {
  return (await api.post(`/v1/platform/partners/${id}/admins`, { email })).data as PlatformPartner;
}

export async function revokePartnerAdmin(id: string, userId: string): Promise<PlatformPartner> {
  return (await api.delete(`/v1/platform/partners/${id}/admins/${userId}`)).data as PlatformPartner;
}
