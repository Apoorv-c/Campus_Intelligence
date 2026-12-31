"use client";

import { API_BASE, ApiFailure, ErrorBody } from "./api";

export type DocumentItem = {
  id: string;
  kind: string;
  label: string;
  status: string;
  file_name: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  has_file: boolean;
  uploaded_at: string | null;
  verified_at: string | null;
  return_reason: string | null;
  ai_suggestion: Record<string, unknown> | null;
  ai_checked_at: string | null;
  ai_confidence: string | null;
  version: number;
};

export type ApplicationItem = {
  id: string;
  application_no: string;
  enquiry_id: string | null;
  applicant_name: string;
  mobile: string;
  email: string | null;
  date_of_birth: string;
  programme_id: string;
  intake_id: string;
  programme_code?: string;
  programme_name?: string;
  intake_name?: string;
  guardian_name: string | null;
  guardian_mobile: string | null;
  guardian_email: string | null;
  previous_school: string | null;
  board_or_university: string | null;
  marks_percentage: number | null;
  status: string;
  status_label: string;
  version: number;
  created_at: string;
  recommended_at: string | null;
  approved_at: string | null;
  accepted_at: string | null;
  enrolled_at: string | null;
  merged_into_id: string | null;
};

export type RuleResult = {
  code: string;
  label: string;
  rule_type: string;
  passed: boolean;
  detail: string;
  source: string;
  effective_date: string;
};

export type Eligibility = {
  checked_on: string;
  age_years: number;
  rules: RuleResult[];
  eligible: boolean;
  documents_verified: boolean;
};

export type FeeInstalment = {
  id: string;
  sequence: number;
  label: string;
  amount_paise: number;
  due_on: string;
  paid_paise: number;
  status: string;
  payment_reference: string | null;
  paid_at: string | null;
};

export type FeePlan = {
  id: string;
  name: string;
  currency: string;
  total_paise: number;
  status: string;
  student_id: string | null;
  instalments: FeeInstalment[];
};

export type Offer = {
  id: string;
  status: string;
  offered_at: string;
  expires_at: string;
  accepted_at: string | null;
};

export type SeatHold = {
  id: string;
  status: string;
  expires_at: string;
  released_at: string | null;
  release_reason: string | null;
};

export type Student = {
  id: string;
  student_no: string;
  full_name: string;
  admitted_on: string;
  status: string;
};

export type Seats = { capacity: number; enrolled: number; holds: number; free: number };

export type ApplicationDetail = {
  item: ApplicationItem;
  documents: DocumentItem[];
  eligibility: Eligibility;
  offer: Offer | null;
  seat_hold: SeatHold | null;
  fee_plan: FeePlan | null;
  student: Student | null;
  seats: Seats;
  waiting_list: { suggested: boolean; message: string } | null;
  offer_reply_days: number;
};

export type BoardStage = { key: string; label: string; count: number };

export type BoardIntake = {
  intake_id: string;
  intake_name: string;
  academic_year: string;
  programme_code: string;
  programme_name: string;
  capacity: number;
  enrolled: number;
  holds: number;
  free: number;
};

export type Board = {
  stages: BoardStage[];
  enquiries_open: number;
  rejected: number;
  intakes: BoardIntake[];
  offer_reply_days: number;
};

export type RuleItem = {
  id: string;
  programme_id: string;
  code: string;
  label: string;
  rule_type: string;
  value: unknown;
  source: string;
  effective_date: string;
  approved_by: string | null;
  approved_at: string;
  is_active: boolean;
  version: number;
};

export type EnquiryItem = {
  id: string;
  enquiry_no: string;
  full_name: string;
  mobile: string;
  email: string | null;
  date_of_birth: string | null;
  programme_id: string;
  intake_id: string | null;
  source: string;
  notes: string | null;
  status: string;
  converted_application_id: string | null;
  programme_name?: string;
  intake_name?: string | null;
  version: number;
  created_at: string;
};

export type ProgrammeOption = { id: string; code: string; name: string };
export type IntakeOption = { id: string; name: string; programme_id: string; academic_year: string };

export type PublicProgramme = {
  programme_id: string;
  code: string;
  name: string;
  level: string | null;
  intakes: {
    intake_id: string;
    name: string;
    academic_year: string;
    starts_on: string | null;
    ends_on: string | null;
    seats: Seats;
    fee: { name: string; total_paise: number; instalments: { label: string; amount_paise: number; due_after_days: number }[] } | null;
  }[];
};

export const RULE_TYPE_LABEL: Record<string, string> = {
  min_age_years: "Minimum age",
  min_percentage: "Minimum class 12 marks (%)",
  required_documents: "Documents needed",
  guardian_under_age: "Guardian needed under age",
};

export const DOC_STATUS_LABEL: Record<string, string> = {
  missing: "Missing",
  uploaded: "Uploaded, waiting check",
  verified: "Verified",
  returned: "Returned",
};

export const SOURCE_LABEL: Record<string, string> = {
  walk_in: "Walk in",
  phone: "Phone",
  camp: "Camp",
  public_form: "Public form",
};

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value.length <= 10 ? `${value}T00:00:00` : value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function statusTone(status: string): string {
  if (["enrolled", "verified", "active", "accepted", "ok"].includes(status)) {
    return "border-emerald-200 bg-emerald-50 text-emerald-800";
  }
  if (["rejected", "returned", "expired", "offer_expired", "merged", "withdrawn"].includes(status)) {
    return "border-red-200 bg-red-50 text-red-800";
  }
  if (["offered", "waiting_list", "pending", "uploaded"].includes(status)) {
    return "border-amber-200 bg-amber-50 text-amber-800";
  }
  return "border-slate-200 bg-slate-100 text-slate-700";
}

export function ruleValueText(rule: RuleItem): string {
  const value = rule.value;
  if (rule.rule_type === "required_documents") {
    const kinds =
      value && typeof value === "object" && Array.isArray((value as { kinds?: unknown }).kinds)
        ? ((value as { kinds: string[] }).kinds ?? [])
        : [];
    return kinds.join(", ");
  }
  if (rule.rule_type === "min_percentage") return `${String(value)}%`;
  if (rule.rule_type === "min_age_years") return `${String(value)} years`;
  if (rule.rule_type === "guardian_under_age") return `Under ${String(value)}`;
  return String(value);
}

export function suggestionRows(suggestion: Record<string, unknown>): { label: string; value: string }[] {
  const order: [string, string][] = [
    ["document_type", "Document type"],
    ["candidate_name", "Name on document"],
    ["date_of_birth", "Date of birth"],
    ["guardian_name", "Guardian name"],
    ["previous_school", "School"],
    ["board_or_university", "Board"],
    ["marks_percentage", "Marks %"],
    ["confidence", "Confidence"],
    ["notes", "Notes"],
  ];
  return order
    .map(([key, label]) => {
      const raw = suggestion[key];
      const text = raw === null || raw === undefined || raw === "" ? "—" : String(raw);
      return { label, value: text };
    })
    .filter((row) => row.value !== "—");
}

export async function uploadDocument(
  applicationId: string,
  documentId: string,
  file: File,
): Promise<{ document: DocumentItem }> {
  const form = new FormData();
  form.append("file", file);
  let res: Response;
  try {
    res = await fetch(
      `${API_BASE}/api/v1/admissions/applications/${applicationId}/documents/${documentId}/file`,
      { method: "POST", credentials: "include", body: form },
    );
  } catch {
    throw new ApiFailure(0, {
      code: "NETWORK",
      message: "Cannot reach the API. Check that it is running.",
    });
  }
  const text = await res.text();
  let json: unknown = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  if (!res.ok) {
    const error = (json as { error?: ErrorBody } | null)?.error;
    throw new ApiFailure(
      res.status,
      error ?? { code: "ERROR", message: `The upload failed (${res.status}).` },
    );
  }
  return json as { document: DocumentItem };
}
