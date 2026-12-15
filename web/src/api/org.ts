import { api } from './client';

/** One fixed licence plan (backend app/services/licensing.py). */
export interface Plan {
  label: string;
  users: number;
  workspaces: number;
}

/** The organisation, its plan, what it uses and what it may (GET /v1/org). */
export interface OrgSummary {
  id: string;
  name: string;
  plan: string;
  plan_label: string;
  seats_used: number;
  seats_allowed: number;
  workspaces_used: number;
  workspaces_allowed: number;
  valid_until: string | null;
  is_active: boolean;
  expired: boolean;
  over_limit: boolean;
  plans?: Record<string, Plan>;
  is_admin?: boolean;
  admin_email?: string | null;
  created_at?: string | null;
  /** The ERP partner this organisation is a client of, if any. */
  partner_id?: string | null;
  partner_name?: string | null;
  /** The software this organisation uses, set by its partner. */
  software?: { id: string; code: string; name: string }[];
}

export type OrgRole = 'owner' | 'staff';

export interface OrgUser {
  id: string;
  email: string;
  role: OrgRole;
  is_active: boolean;
  workspace_ids: string[];
  current_workspace_id: string;
  created_at: string | null;
  is_self: boolean;
}

export interface Workspace {
  id: string;
  name: string;
  member_count: number;
  company_id?: string | null;
}

/** A client company with its locations (workspaces). */
export interface Company {
  id: string;
  name: string;
  gstin: string | null;
  pan: string | null;
  address: string | null;
  is_active: boolean;
  locations: { id: string; name: string; erp_ref: string | null; customers: number }[];
}

export interface Customer {
  id: string;
  location_id: string;
  name: string;
  code: string | null;
  gstin: string | null;
  mobile: string | null;
  email: string | null;
  address: string | null;
  is_active: boolean;
}

export type CustomerInput = Partial<Omit<Customer, 'id' | 'location_id'>>;

export async function listCompanies(): Promise<Company[]> {
  return (await api.get('/v1/org/companies')).data as Company[];
}

export async function addCompany(body: { name: string; gstin?: string | null; pan?: string | null; address?: string | null }): Promise<Company> {
  return (await api.post('/v1/org/companies', body)).data as Company;
}

export async function changeCompany(id: string, body: { name?: string; gstin?: string | null; pan?: string | null; address?: string | null; is_active?: boolean }): Promise<Company> {
  return (await api.patch(`/v1/org/companies/${id}`, body)).data as Company;
}

export async function moveWorkspace(workspaceId: string, companyId: string): Promise<Workspace> {
  return (await api.put(`/v1/org/workspaces/${workspaceId}/company`, { company_id: companyId })).data as Workspace;
}

export async function listCustomers(workspaceId: string, includeInactive = false): Promise<Customer[]> {
  return (await api.get(`/v1/org/workspaces/${workspaceId}/customers`, { params: { include_inactive: includeInactive } })).data as Customer[];
}

export async function addCustomer(workspaceId: string, body: CustomerInput): Promise<Customer> {
  return (await api.post(`/v1/org/workspaces/${workspaceId}/customers`, body)).data as Customer;
}

export async function changeCustomer(id: string, body: CustomerInput): Promise<Customer> {
  return (await api.patch(`/v1/org/customers/${id}`, body)).data as Customer;
}

export async function getOrg(): Promise<OrgSummary> {
  return (await api.get('/v1/org')).data as OrgSummary;
}

export async function listOrgUsers(): Promise<OrgUser[]> {
  return (await api.get('/v1/org/users')).data as OrgUser[];
}

export async function addOrgUser(body: { email: string; password: string; role: OrgRole; workspace_ids: string[] }): Promise<OrgUser> {
  return (await api.post('/v1/org/users', body)).data as OrgUser;
}

export async function changeOrgUser(id: string, body: { role?: OrgRole; workspace_ids?: string[]; is_active?: boolean }): Promise<OrgUser> {
  return (await api.patch(`/v1/org/users/${id}`, body)).data as OrgUser;
}

export async function setOrgUserPassword(id: string, newPassword: string): Promise<void> {
  await api.post(`/v1/org/users/${id}/password`, { new_password: newPassword });
}

export async function listWorkspaces(): Promise<Workspace[]> {
  return (await api.get('/v1/org/workspaces')).data as Workspace[];
}

export async function addWorkspace(name: string): Promise<Workspace> {
  return (await api.post('/v1/org/workspaces', { name })).data as Workspace;
}

export async function renameWorkspace(id: string, name: string): Promise<Workspace> {
  return (await api.patch(`/v1/org/workspaces/${id}`, { name })).data as Workspace;
}

/** A key another program (MRBuddy, say) uses for the invoice API, for one workspace. */
export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  workspace_id: string;
  workspace_name: string | null;
  software_id?: string | null;
  created_at: string | null;
  last_used_at: string | null;
  revoked: boolean;
  /** Only in the response that made it: shown once. */
  key?: string;
}

export async function listApiKeys(): Promise<ApiKey[]> {
  return (await api.get('/v1/org/api-keys')).data as ApiKey[];
}

export async function createApiKey(name: string, workspaceId: string, softwareCode?: string): Promise<ApiKey> {
  return (await api.post('/v1/org/api-keys', { name, workspace_id: workspaceId, software_code: softwareCode })).data as ApiKey;
}

export async function revokeApiKey(id: string): Promise<void> {
  await api.delete(`/v1/org/api-keys/${id}`);
}

// --- platform admin ---------------------------------------------------------------

export async function listOrgs(): Promise<OrgSummary[]> {
  return (await api.get('/v1/platform/orgs')).data as OrgSummary[];
}

export async function listPlans(): Promise<Record<string, Plan>> {
  return (await api.get('/v1/platform/orgs/plans')).data as Record<string, Plan>;
}

export async function createOrg(body: {
  name: string; plan: string; valid_until?: string | null; workspace_name?: string;
  admin_email: string; admin_password: string;
}): Promise<OrgSummary> {
  return (await api.post('/v1/platform/orgs', body)).data as OrgSummary;
}

export async function changeOrg(id: string, body: { plan?: string; valid_until?: string | null; clear_valid_until?: boolean; is_active?: boolean; partner_id?: string }): Promise<OrgSummary> {
  return (await api.patch(`/v1/platform/orgs/${id}`, body)).data as OrgSummary;
}

/** The error a refused request explains itself with, else a fallback. */
export function reason(e: unknown, fallback: string): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}
