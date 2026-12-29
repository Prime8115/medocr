import { api } from './client';

/** A Field Master field (backend services/field_config.py, docs/FIELD_SETTINGS.md). */
export interface FieldDef {
  id: string;
  code: string;
  name: string;
  field_type: 'header' | 'detail';
  data_type: 'string' | 'number' | 'decimal' | 'date' | 'boolean';
  description: string | null;
  aliases: string[];
  sample_values: string[];
  default_requirement: Requirement;
  enabled_by_default: boolean;
  is_builtin: boolean;
  is_active: boolean;
  partner_id: string | null;
  /** How the partner API names it: number 9, "ExpDate". */
  number?: number | null;
  api_name?: string | null;
  /** A regular expression the whole value must match. */
  validation_rule?: string | null;
}

export type Requirement = 'mandatory' | 'optional';

export interface Setting {
  enabled: boolean;
  requirement: Requirement;
  source: 'master' | 'software' | 'client';
}

export interface SoftwareFieldRow extends FieldDef {
  master: Setting;
  software: { enabled: boolean; requirement: Requirement } | null;
  effective: Setting;
}

export interface ClientFieldRow extends FieldDef {
  master: Setting;
  software: { enabled: boolean; requirement: Requirement } | null;
  default: Setting;
  client: { enabled: boolean | null; requirement: Requirement | null } | null;
  effective: Setting;
}

export interface SettingChange {
  code: string;
  enabled?: boolean | null;
  requirement?: Requirement | null;
  reset?: boolean;
}

export interface HistoryEntry {
  at: string | null;
  scope: 'master' | 'software' | 'client';
  field_code: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  by: string | null;
}

export type FieldScope = 'platform' | 'partner';
export type FieldInput = Partial<Omit<FieldDef, 'id' | 'is_builtin' | 'enabled_by_default' | 'partner_id' | 'number'>> & {
  /** Documents (their ids) that return a new field from the start. */
  map_to?: number[];
};

const base = (scope: FieldScope) => (scope === 'platform' ? '/v1/platform/fields' : '/v1/partner/fields');

export async function listFields(scope: FieldScope): Promise<FieldDef[]> {
  return (await api.get(base(scope))).data as FieldDef[];
}

export async function addField(scope: FieldScope, body: FieldInput): Promise<FieldDef> {
  return (await api.post(base(scope), body)).data as FieldDef;
}

export async function changeField(scope: FieldScope, id: string, body: FieldInput): Promise<FieldDef> {
  return (await api.patch(`${base(scope)}/${id}`, body)).data as FieldDef;
}

type Named = { id: string; code: string; name: string };

export async function getSoftwareFields(softwareId: string): Promise<{ software: Named; fields: SoftwareFieldRow[] }> {
  return (await api.get(`/v1/partner/software/${softwareId}/fields`)).data;
}

export async function setSoftwareFields(softwareId: string, fields: SettingChange[]): Promise<{ software: Named; fields: SoftwareFieldRow[] }> {
  return (await api.put(`/v1/partner/software/${softwareId}/fields`, { fields })).data;
}

export async function softwareFieldHistory(softwareId: string): Promise<HistoryEntry[]> {
  return (await api.get(`/v1/partner/software/${softwareId}/fields/history`)).data as HistoryEntry[];
}

export async function getClientFields(orgId: string, softwareId: string): Promise<{ client: { id: string; name: string }; software: Named; fields: ClientFieldRow[] }> {
  return (await api.get(`/v1/partner/clients/${orgId}/software/${softwareId}/fields`)).data;
}

export async function setClientFields(orgId: string, softwareId: string, fields: SettingChange[]): Promise<{ client: { id: string; name: string }; software: Named; fields: ClientFieldRow[] }> {
  return (await api.put(`/v1/partner/clients/${orgId}/software/${softwareId}/fields`, { fields })).data;
}

export async function clientFieldHistory(orgId: string, softwareId: string): Promise<HistoryEntry[]> {
  return (await api.get(`/v1/partner/clients/${orgId}/software/${softwareId}/fields/history`)).data as HistoryEntry[];
}

/** A setting in words: "Mandatory", "Optional" or "Disabled". */
export function settingLabel(s: { enabled: boolean | null; requirement: Requirement | null } | null | undefined): string {
  if (!s || s.enabled === null) return s?.requirement ? (s.requirement === 'mandatory' ? 'Mandatory' : 'Optional') : '—';
  if (!s.enabled) return 'Disabled';
  return s.requirement === 'mandatory' ? 'Mandatory' : 'Optional';
}
