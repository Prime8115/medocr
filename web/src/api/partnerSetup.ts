import { api } from './client';
import type { FieldDef } from './fields';

/** What a partner sets up in its portal (backend services/partner_setup.py, docs/PARTNER_API.md). */
export interface BusinessType {
  id: number;
  code: string;
  name: string;
  is_active: boolean;
  documents: number;
  software: number;
}

export interface PartnerDocument {
  id: number;
  code: string;
  name: string;
  business_type_id: number;
  business_type: string;
  business_type_code: string;
  confidence_threshold: number;
  max_rechecks: number;
  /** The client issues it (a sales invoice) rather than receives it. */
  issued_by_client: boolean;
  is_active: boolean;
  fields: number;
  mandatory_fields: number;
}

export interface MappableField extends FieldDef {
  mapped: boolean;
  mandatory: boolean;
  sequence: number | null;
}

export interface Mapping { document: PartnerDocument; fields: MappableField[] }

export interface PartnerUser {
  id: string;
  name: string | null;
  email: string;
  mobile: string | null;
  role: 'admin' | 'user';
  is_active: boolean;
  must_change_password: boolean;
  locked: boolean;
  /** False for someone who also has their own MediScan account. */
  portal_only: boolean;
  last_login_at: string | null;
}

export async function listBusinessTypes(): Promise<BusinessType[]> {
  return (await api.get('/v1/partner/business-types')).data as BusinessType[];
}
export async function addBusinessType(body: { code: string; name: string }): Promise<BusinessType> {
  return (await api.post('/v1/partner/business-types', body)).data as BusinessType;
}
export async function changeBusinessType(id: number, body: { name?: string; is_active?: boolean }): Promise<BusinessType> {
  return (await api.patch(`/v1/partner/business-types/${id}`, body)).data as BusinessType;
}
export async function deleteBusinessType(id: number): Promise<void> {
  await api.delete(`/v1/partner/business-types/${id}`);
}

export type DocumentInput = Partial<Pick<PartnerDocument, 'business_type_id' | 'code' | 'name' | 'confidence_threshold' | 'max_rechecks' | 'issued_by_client' | 'is_active'>>;

export async function listPartnerDocuments(): Promise<PartnerDocument[]> {
  return (await api.get('/v1/partner/documents')).data as PartnerDocument[];
}
export async function addPartnerDocument(body: DocumentInput): Promise<PartnerDocument> {
  return (await api.post('/v1/partner/documents', body)).data as PartnerDocument;
}
export async function changePartnerDocument(id: number, body: DocumentInput): Promise<PartnerDocument> {
  return (await api.patch(`/v1/partner/documents/${id}`, body)).data as PartnerDocument;
}
export async function deletePartnerDocument(id: number): Promise<void> {
  await api.delete(`/v1/partner/documents/${id}`);
}

export async function getMapping(id: number): Promise<Mapping> {
  return (await api.get(`/v1/partner/documents/${id}/fields`)).data as Mapping;
}
export async function saveMapping(id: number, fields: { code: string; mandatory: boolean }[]): Promise<Mapping> {
  return (await api.put(`/v1/partner/documents/${id}/fields`, { fields })).data as Mapping;
}
export async function copyMapping(id: number, from: number): Promise<Mapping> {
  return (await api.post(`/v1/partner/documents/${id}/fields/copy`, { from_document_id: from })).data as Mapping;
}

export async function listPartnerUsers(): Promise<PartnerUser[]> {
  return (await api.get('/v1/partner/users')).data as PartnerUser[];
}
export async function addPartnerUser(body: { name: string; email: string; mobile: string | null; role: string; password: string }): Promise<PartnerUser> {
  return (await api.post('/v1/partner/users', body)).data as PartnerUser;
}
export async function changePartnerUser(id: string, body: { name?: string; mobile?: string | null; role?: string; is_active?: boolean }): Promise<PartnerUser> {
  return (await api.patch(`/v1/partner/users/${id}`, body)).data as PartnerUser;
}
export async function resetPartnerUserPassword(id: string, password: string): Promise<PartnerUser> {
  return (await api.post(`/v1/partner/users/${id}/password`, { password })).data as PartnerUser;
}

// --- training the partner's own fields ----------------------------------------------

export interface Training {
  id: number;
  document_id: number;
  document: string;
  business_type: string;
  field_code: string;
  status: 'PENDING' | 'TRAINING' | 'ACTIVE' | 'NEEDS_SAMPLES';
  /** Whether the API returns the field now. */
  returned: boolean;
  forced: boolean;
  accuracy: number | null;
  target: number;
  samples: number;
  waiting: number;
  enough: number;
  message: string | null;
  labels: string[];
}
export interface TrainingSample {
  id: number;
  source: 'ADMIN_UPLOAD' | 'CONFIRMED_SCAN';
  file_name: string | null;
  scan_id: number | null;
  expected: string | string[];
  found: string | (string | null)[] | null;
  correct: boolean | null;
  label: string | null;
  error: string | null;
  waiting: boolean;
}

export async function listTrainings(): Promise<Training[]> {
  return (await api.get('/v1/partner/trainings')).data as Training[];
}
export async function listTrainingSamples(id: number): Promise<TrainingSample[]> {
  return (await api.get(`/v1/partner/trainings/${id}/samples`)).data as TrainingSample[];
}
export async function addTrainingSample(id: number, file: File, expected: string[]): Promise<TrainingSample> {
  const form = new FormData();
  form.append('file', file);
  expected.forEach((v) => form.append('expected', v));
  return (await api.post(`/v1/partner/trainings/${id}/samples`, form, { timeout: 120000 })).data as TrainingSample;
}
export async function deleteTrainingSample(id: number, sampleId: number): Promise<void> {
  await api.delete(`/v1/partner/trainings/${id}/samples/${sampleId}`);
}
export async function forceTraining(id: number, forced: boolean): Promise<void> {
  await api.put(`/v1/partner/trainings/${id}/forced`, { forced });
}
