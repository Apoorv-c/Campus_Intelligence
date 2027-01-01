"use client";

import { ApiFailure } from "./api";

export function errorText(err: unknown, withFields = true): string {
  if (err instanceof ApiFailure) {
    const values = Object.values(err.fields ?? {});
    if (withFields && values.length > 0) return `${err.message} ${values.join(" ")}`;
    return err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

export function inr(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) return "-";
  return `₹${(paise / 100).toLocaleString("en-IN")}`;
}

export function shortDate(value: string | null | undefined): string {
  if (!value) return "-";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export function shortDateTime(value: string | null | undefined): string {
  if (!value) return "-";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function dayName(value: number): string {
  const names = ["", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  return names[value] ?? "";
}

export function deliveryStatusName(status: string): string {
  const names: Record<string, string> = {
    pending: "Waiting",
    scheduled: "Scheduled",
    sent: "Sent",
    email_delayed: "Email delayed",
    skipped_consent: "Not sent: consent withdrawn",
    skipped_link_unverified: "Not sent: link not verified",
    skipped_link_paused: "Not sent: access paused (18)",
    skipped_guardian_blocked: "Not sent: contact blocked",
    skipped_no_channel: "Not sent: no email",
    combined_summary: "Combined into weekly summary",
    cancelled: "Cancelled",
  };
  return names[status] ?? status;
}

// ---------- staff types ----------

export type Topic = { id: string; code: string; name: string; description: string | null; legal_duty: boolean };

export type Template = {
  id: string;
  code: string;
  name: string;
  topic: string;
  language: string;
  version_no: number;
  title: string;
  body: string;
  status: string;
  approved_at: string | null;
  is_approved: boolean;
};

export type StudentOption = {
  id: string;
  student_no: string;
  full_name: string;
  section_id: string | null;
  section_name: string | null;
  programme_code: string;
};

export type GuardLink = {
  id: string;
  student_id: string;
  guardian_id: string;
  relationship: string;
  status: string;
  student_name?: string;
  student_no?: string;
  guardian_name?: string;
  pause_reason?: string | null;
  consents?: { topic: string; granted: boolean; changed_at: string }[];
};

export type Guardian = {
  id: string;
  full_name: string;
  mobile: string;
  mobile_masked: string;
  email: string | null;
  email_masked: string;
  preferred_language: string;
  user_id: string | null;
  status: string;
  blocked_reason: string | null;
  links: GuardLink[];
};

export type GuardianTask = {
  id: string;
  guardian_id: string;
  kind: string;
  note: string | null;
  status: string;
  created_at: string;
};

export type PreviewCounts = { to_send: number; not_sent: number; reasons: Record<string, number>; students: number };

export type Preview = {
  counts: PreviewCounts;
  to_send: number;
  not_sent: number;
  students_portal: number;
  not_sent_list: { student_name: string; guardian_name: string | null; reason: string; reason_text: string }[];
  samples: { guardian_name: string; student_name: string; title: string; text: string; channels: string[] }[];
  needs_approval: boolean;
  approval_reasons: string[];
  message: string;
};

export type Notice = {
  id: string;
  topic: string;
  template_code: string;
  language: string;
  title: string;
  body: string;
  urgency: string;
  status: string;
  preview: Preview | null;
  requested_by: string | null;
  approved_by: string | null;
  scheduled_for: string | null;
  sent_at: string | null;
  created_at: string;
  version: number;
  delivery_counts?: Record<string, number>;
};

export type Delivery = {
  id: string;
  student_name: string;
  student_no: string;
  guardian_name: string | null;
  recipient_type: string;
  channel: string;
  contact_masked: string;
  language: string;
  title: string;
  status: string;
  reason: string | null;
  scheduled_for: string | null;
  sent_at: string | null;
};

export type Message = { id: string; sender: string; body: string; created_at: string };

export type Conversation = {
  id: string;
  guardian_name: string | null;
  student_name: string | null;
  subject: string;
  office: string;
  status: string;
  due_at: string | null;
  overdue: boolean;
  closed_at: string | null;
  created_at: string;
  messages?: Message[];
};

// ---------- guardian portal types ----------

export type PortalChild = {
  student_id: string;
  link_id: string;
  link_status: string;
  full_name: string;
  student_no: string;
  paused: boolean;
  section_name: string | null;
  programme_code: string;
};

export type PortalFees = {
  plan_id: string;
  name: string;
  currency: string;
  total_paise: number;
  paid_paise: number;
  outstanding_paise: number;
  instalments: { sequence: number; label: string; amount_paise: number; paid_paise: number; due_on: string | null; status: string }[];
  next_due: { sequence: number; label: string; amount_paise: number; due_on: string | null } | null;
  pay_online: boolean;
  pay_note: string;
  payment_instructions: {
    bank_name: string | null;
    account_name: string | null;
    account_number: string | null;
    reference: string | null;
    amount_note: string;
  };
};

export type PortalData = {
  guardian: { full_name: string; preferred_language: string };
  children: PortalChild[];
  student: PortalChild | null;
  cards: {
    fees: PortalFees | null;
    fees_error: string | null;
    receipts: { id: string; receipt_no: string; amount_paise: number; issued_on: string; url: string }[];
    timetable: {
      course_code: string;
      course_name: string;
      day_of_week: number;
      day_name: string | null;
      start_time: string | null;
      end_time: string | null;
      slot_label: string;
      room_name: string | null;
      teacher_name: string | null;
    }[];
    notices: { notice_id: string; topic: string; title: string; body: string; status: string; created_at: string }[];
  } | null;
  consents: { topic: string; name: string; description: string | null; granted: boolean }[];
  languages: Record<string, string>;
  reply_max_chars: number;
  message: string | null;
};
