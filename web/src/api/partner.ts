import { api } from './client';
import type { OrgSummary, Plan } from './org';

/** An ERP partner as its admin sees it (GET /v1/partner, docs/PARTNER_TIER.md). */
export interface PartnerSummary {
  id: string;
  /** The number and short code its programs know it by. */
  number?: number | null;
  code?: string | null;
  name: string;
  is_active: boolean;
  /** The partner's ERP receiver; may carry {erp_ref} and {workspace_id}. */
  receiver_url: string | null;
  profile: string | null;
  has_secret: boolean;
  /** MediScan's people check what its automatic rechecks leave in doubt. */
  review_enabled?: boolean;
  clients: number;
  contact_person?: string | null;
  email?: string | null;
  mobile?: string | null;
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
  company_id?: string | null;
}

export interface ClientCompany {
  id: string;
  name: string;
  gstin: string | null;
  is_active: boolean;
}

/** One of the partner's software products (PDISPLUS, MRBuddy...). */
export interface SoftwareProduct {
  id: string;
  code: string;
  name: string;
  description: string | null;
  is_active: boolean;
  clients?: number;
  number?: number | null;
  /** What this software scans (docs/PARTNER_API.md). */
  business_type_id?: number | null;
}

/** One client organisation: its licence and workspaces - never its bills. */
export interface PartnerClient extends OrgSummary {
  workspaces: ClientWorkspace[];
  software_ids?: string[];
  companies?: ClientCompany[];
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

export async function listSoftware(): Promise<SoftwareProduct[]> {
  return (await api.get('/v1/partner/software')).data as SoftwareProduct[];
}

export async function addSoftware(body: { code: string; name: string; description?: string | null; business_type_id?: number | null }): Promise<SoftwareProduct> {
  return (await api.post('/v1/partner/software', body)).data as SoftwareProduct;
}

export async function changeSoftware(id: string, body: { name?: string; description?: string | null; is_active?: boolean; business_type_id?: number | null }): Promise<SoftwareProduct> {
  return (await api.patch(`/v1/partner/software/${id}`, body)).data as SoftwareProduct;
}

export async function setClientSoftware(orgId: string, softwareIds: string[]): Promise<PartnerClient> {
  return (await api.put(`/v1/partner/clients/${orgId}/software`, { software_ids: softwareIds })).data as PartnerClient;
}

export async function addClientCompany(orgId: string, body: { name: string; gstin?: string | null }): Promise<PartnerClient> {
  return (await api.post(`/v1/partner/clients/${orgId}/companies`, body)).data as PartnerClient;
}

export async function addClientLocation(orgId: string, body: { name: string; company_id?: string; erp_ref?: string | null }): Promise<PartnerClient> {
  return (await api.post(`/v1/partner/clients/${orgId}/workspaces`, body)).data as PartnerClient;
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

export interface NewPartner {
  name: string;
  code?: string | null;
  contact_person?: string | null;
  email?: string | null;
  mobile?: string | null;
  admin_email?: string | null;
  admin_password?: string | null;
}

export async function createPartner(body: NewPartner): Promise<PlatformPartner> {
  return (await api.post('/v1/platform/partners', body)).data as PlatformPartner;
}

export async function changePartner(id: string, body: { name?: string; code?: string | null; is_active?: boolean; review_enabled?: boolean; contact_person?: string | null; email?: string | null; mobile?: string | null }): Promise<PlatformPartner> {
  return (await api.patch(`/v1/platform/partners/${id}`, body)).data as PlatformPartner;
}

export async function grantPartnerAdmin(id: string, email: string): Promise<PlatformPartner> {
  return (await api.post(`/v1/platform/partners/${id}/admins`, { email })).data as PlatformPartner;
}

export async function revokePartnerAdmin(id: string, userId: string): Promise<PlatformPartner> {
  return (await api.delete(`/v1/platform/partners/${id}/admins/${userId}`)).data as PlatformPartner;
}
