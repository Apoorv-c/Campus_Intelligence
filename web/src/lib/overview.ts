"use client";

import { ApiFailure } from "./api";

export type StageCount = { key: string; label: string; count: number };

export type StuckItem = {
  kind: string;
  id: string | null;
  reference: string;
  title: string;
  action: string;
  owner_role: string;
  owner: string;
  since: string | null;
  age_days: number;
  age_hours: number;
  link: string;
};

export type ApprovalAction = {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
};

export type ApprovalItem = {
  kind: string;
  id: string;
  reference: string;
  title: string;
  detail: string;
  owner_role: string;
  owner: string;
  requester_name: string | null;
  since: string | null;
  age_days: number;
  age_hours: number;
  can_approve: boolean;
  blocked_reason: string | null;
  action: ApprovalAction | null;
  link: string;
};

export type Overview = {
  generated_at: string;
  stuck_after_days: number;
  stages: StageCount[];
  enquiries_open: number;
  by_status: StageCount[];
  stuck: StuckItem[];
  stuck_count: number;
  approvals: ApprovalItem[];
  approvals_count: number;
  outbox: { pending: number; processed: number; failed: number };
};

export type FunnelStep = {
  key: string;
  label: string;
  count: number;
  from_previous_percent: number | null;
  from_enquiries_percent: number | null;
};

export type FunnelProgramme = {
  programme_id: string;
  code: string;
  name: string;
  total: number;
  submitted: number;
  recommended: number;
  offered: number;
  accepted: number;
  enrolled: number;
};

export type FunnelReport = {
  generated_at: string;
  filters: { programme_id: string | null; intake_id: string | null; from: string | null; to: string | null };
  enquiries: { total: number; converted: number };
  applications_total: number;
  funnel: FunnelStep[];
  by_status: StageCount[];
  by_programme: FunnelProgramme[];
};

export type CollectionSummary = {
  demand_paise: number;
  collected_paise: number;
  waived_paise: number;
  outstanding_paise: number;
  credit_paise: number;
  refunded_paise: number;
  active_plans: number;
  collection_percent: number;
};

export type CollectionRow = {
  code?: string;
  name?: string;
  students?: number;
  sequence?: number;
  label?: string;
  plans?: number;
  month?: string;
  receipts?: number;
  demand_paise: number;
  collected_paise: number;
  waived_paise?: number;
  outstanding_paise: number;
};

export type CollectionReport = {
  generated_at: string;
  summary: CollectionSummary;
  by_programme: CollectionRow[];
  by_instalment: CollectionRow[];
  by_month: CollectionRow[];
};

export function errorText(err: unknown, fallback: string): string {
  if (err instanceof ApiFailure) {
    if (err.status === 403) return "Your role cannot open this screen.";
    return err.message || fallback;
  }
  return fallback;
}

export function ageText(days: number, hours: number): string {
  if (days >= 1) return `${days} day${days === 1 ? "" : "s"}`;
  if (hours >= 1) return `${hours} hour${hours === 1 ? "" : "s"}`;
  return "less than 1 hour";
}

export function shortDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
}

export function kindLabel(kind: string): string {
  const names: Record<string, string> = {
    application: "Application",
    enquiry: "Enquiry",
    timetable_version: "Timetable",
    notice: "Notice",
    finance_approval: "Finance",
    load_exception: "Faculty",
    guardian_task: "Guardian task",
    conversation: "Guardian reply",
    payment: "Bank line",
  };
  return names[kind] ?? kind;
}
