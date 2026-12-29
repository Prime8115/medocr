import { api } from './client';

/** One value of a scan's result, as the partner API gives it (docs/PARTNER_API.md). */
export interface ScanValue {
  fieldId: number;
  fieldName: string;
  /** Its display name, where the screen asked for it. */
  name?: string;
  value: string | null;
  confidence: number | null;
  mandatory: boolean;
  fieldStatus: 'OK' | 'LOW_CONFIDENCE' | 'MISSING' | 'INVALID' | 'TRAINING' | 'CORRECTED';
  previousValue?: string | null;
  correctedBy?: 'AUTO_RECHECK' | 'MEDISCAN_REVIEW' | 'PARTNER_CONFIRM' | null;
}
export interface ScanRow { rowNo: number; fields: ScanValue[] }
export interface Validation { code: string; message?: string; fieldId?: number; fieldName?: string; rowNo?: number }
export interface ScanResult { header: ScanValue[]; details: ScanRow[]; validations: Validation[]; overallConfidence: number | null }

export interface PageImage { page: number; pages: number; width: number; height: number; image: string }

/** A recheck waiting for MediScan's people (GET /v1/platform/reviews). */
export interface Review {
  id: number;
  wauid: string;
  partner: string;
  environment: string;
  business_type: string;
  document: string;
  client_code: string;
  level: 'DOCUMENT' | 'FIELD';
  reason: string | null;
  attempt_no: number;
  pages: number | null;
  requested_by: string | null;
  requested_at: string;
  waiting_minutes: number;
}
export interface ReviewDetail extends Review {
  threshold: number;
  result: ScanResult;
  asked: { fieldId: number; rowNo: number | null; userValue: string | null }[];
}
export interface ReviewedValues {
  header: { field_id: number; value: string | null }[];
  details: { row_no: number; fields: { field_id: number; value: string | null }[] }[];
}

const reviews = '/v1/platform/reviews';

export async function listReviews(): Promise<Review[]> {
  return (await api.get(reviews)).data as Review[];
}
export async function getReview(id: number): Promise<ReviewDetail> {
  return (await api.get(`${reviews}/${id}`)).data as ReviewDetail;
}
export async function reviewPage(id: number, page: number): Promise<PageImage> {
  return (await api.get(`${reviews}/${id}/source`, { params: { page } })).data as PageImage;
}
export async function completeReview(id: number, body: ReviewedValues): Promise<void> {
  await api.post(`${reviews}/${id}/complete`, body);
}

/** "3 days", "2 h 5 min", "12 min". */
export function waited(minutes: number): string {
  if (minutes >= 2880) return `${Math.floor(minutes / 1440)} days`;
  if (minutes >= 60) return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
  return `${minutes} min`;
}
