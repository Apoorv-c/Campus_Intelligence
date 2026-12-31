"use client";

import { API_BASE, ApiFailure, ErrorBody } from "./api";

export type PaymentItem = {
  id: string;
  bank_account_id: string;
  value_date: string;
  direction: string;
  amount_paise: number;
  bank_reference: string;
  narration: string | null;
  status: string;
  status_label: string;
  not_fee_reason: string | null;
  match_formula: string | null;
  match_score: number | null;
  allocated_paise?: number;
  unallocated_paise?: number;
  version: number;
  created_at: string;
};

export type Candidate = {
  student_id: string | null;
  student_no: string | null;
  name: string;
  application_id: string;
  application_no: string;
  fee_plan_id: string;
  instalment_id: string;
  instalment_label: string;
  due_on: string;
  amount_due_paise: number;
  total_due_paise: number;
  open_instalments: number;
  score: number;
  reasons: { amount: number; reference: number; name: number; date: number };
  reason_text: { amount: string; reference: string; name: string; date: string };
};

export type CandidatesResponse = {
  payment: PaymentItem;
  formula: string;
  automatic_from: number;
  automatic_margin: number;
  auto: { matched: boolean; score: number | null; student_id: string | null; application_no: string | null; rule: string };
  candidates: Candidate[];
};

export type AllocationRow = {
  id: string;
  instalment_id: string | null;
  student_id: string;
  kind: string;
  amount_paise: number;
  receipt_id: string;
  receipt_no?: string;
  instalment_label?: string | null;
  student_no?: string;
  student_name?: string;
  status?: string;
  reversal_reason?: string | null;
};

export type PaymentDetail = {
  payment: PaymentItem;
  allocations: AllocationRow[];
};

export type AllocationResponse = {
  status: string;
  auto: boolean;
  match_formula: string;
  match_score: number | null;
  payment: PaymentItem;
  receipt_no: string | null;
  receipts: ReceiptItem[];
  student: { id: string; student_no: string; name: string } | null;
  allocations: AllocationRow[];
  events: string[];
  note: string | null;
};

export type ReceiptItem = {
  id: string;
  receipt_no: string;
  payment_id: string;
  student_id: string;
  amount_paise: number;
  issued_on: string;
  note: string | null;
  student_name?: string;
  student_no?: string;
  application_no?: string | null;
  bank_reference?: string;
  narration?: string | null;
};

export type ApprovalItem = {
  id: string;
  kind: string;
  status: string;
  student_id: string;
  instalment_id: string | null;
  amount_paise: number;
  reason: string;
  requested_by: string;
  requested_by_name?: string | null;
  decided_by: string | null;
  decided_by_name?: string | null;
  decided_at: string | null;
  decision_note: string | null;
  student_name?: string;
  student_no?: string;
  application_no?: string;
  instalment_label?: string;
  created_at: string;
};

export type StudentOption = {
  student_id: string | null;
  student_no: string | null;
  full_name: string;
  application_id: string | null;
  application_no: string;
  programme_code: string;
  programme_name: string;
  fee_plan_id: string;
  total_paise: number;
  scholarship_paise: number;
  due_paise: number;
  credit_paise: number;
  enrolled: boolean;
};

export type LedgerInstalment = {
  id: string;
  sequence: number;
  label: string;
  amount_paise: number;
  due_on: string;
  paid_paise: number;
  waived_paise: number;
  due_paise: number;
  status: string;
  payment_reference: string | null;
  paid_at: string | null;
};

export type LedgerEntry = {
  date: string;
  kind: string;
  description: string;
  reference: string;
  debit_paise: number;
  credit_paise: number;
  balance_paise: number;
};

export type Ledger = {
  student: { id: string; student_no: string; full_name: string };
  plan: {
    id: string;
    name: string;
    currency: string;
    total_paise: number;
    gross_paise: number;
    scholarship_paise: number;
    fee_heads: { code: string; label: string; amount_paise: number; refundable?: boolean }[];
    status: string;
    instalments: LedgerInstalment[];
  };
  entries: LedgerEntry[];
  summary: {
    charged_paise: number;
    paid_paise: number;
    credited_paise: number;
    reversed_paise: number;
    waived_paise: number;
    refunded_paise: number;
    due_paise: number;
    credit_paise: number;
    total_paise: number;
    scholarship_paise: number;
    gross_paise: number;
  };
};

export type BankAccount = {
  id: string;
  name: string;
  bank_name: string | null;
  account_number: string;
  is_active: boolean;
};

export type FinanceOverview = {
  queue: number;
  matched: number;
  not_fee: number;
  unmatched_paise: number;
  received_paise: number;
  credit_paise: number;
  pending_approvals: number;
  last_statement: {
    id: string;
    file_name: string | null;
    lines: number;
    new: number;
    already_known: number;
    matched: number;
    in_queue: number;
    created_at: string;
  } | null;
  match_formula: string;
  auto_match_from: number;
  auto_match_margin: number;
};

export const PAYMENT_STATUS_LABEL: Record<string, string> = {
  unmatched: "In queue",
  partly_allocated: "Partly allocated",
  matched: "Matched",
  not_fee: "Not a fee",
};

export const APPROVAL_KIND_LABEL: Record<string, string> = {
  refund: "Refund",
  waiver: "Waiver",
};

export const LEDGER_KIND_LABEL: Record<string, string> = {
  charge: "Charge",
  payment: "Payment",
  credit: "Credit kept",
  reversal: "Reversal",
  waiver: "Waiver",
  refund: "Refund",
};

export function formatPaise(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) return "—";
  const negative = paise < 0;
  const value = Math.abs(Math.trunc(paise));
  const rupees = Math.floor(value / 100);
  const rest = value % 100;
  const text =
    rest === 0
      ? rupees.toLocaleString("en-IN")
      : (value / 100).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${negative ? "-" : ""}₹${text}`;
}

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

export function paymentTone(status: string): string {
  if (status === "matched") return "border-emerald-200 bg-emerald-50 text-emerald-800";
  if (status === "not_fee") return "border-slate-200 bg-slate-100 text-slate-700";
  if (status === "partly_allocated") return "border-amber-200 bg-amber-50 text-amber-800";
  return "border-sky-200 bg-sky-50 text-sky-800";
}

export function ledgerTone(status: string): string {
  if (status === "paid") return "border-emerald-200 bg-emerald-50 text-emerald-800";
  if (status === "partly_paid") return "border-amber-200 bg-amber-50 text-amber-800";
  return "border-slate-200 bg-slate-100 text-slate-700";
}

export function approvalTone(status: string): string {
  if (status === "approved") return "border-emerald-200 bg-emerald-50 text-emerald-800";
  if (status === "rejected") return "border-red-200 bg-red-50 text-red-800";
  return "border-amber-200 bg-amber-50 text-amber-800";
}

export function rupeesToPaise(raw: string): number | null {
  const clean = raw.replace(/,/g, "").replace(/₹/g, "").trim();
  if (!clean) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(clean)) return null;
  const [whole, fraction = ""] = clean.split(".");
  const paise = Number(whole) * 100 + Number((fraction + "00").slice(0, 2));
  return Number.isSafeInteger(paise) && paise > 0 ? paise : null;
}

function makeKey(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export async function postAllocation(
  paymentId: string,
  body: Record<string, unknown>,
  idempotencyKey?: string,
): Promise<AllocationResponse> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/v1/payments/${paymentId}/allocations`, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey ?? makeKey("alloc"),
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiFailure(0, { code: "NETWORK", message: "Cannot reach the API. Check that it is running." });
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
    throw new ApiFailure(res.status, error ?? { code: "ERROR", message: `The request failed (${res.status}).` });
  }
  return json as AllocationResponse;
}

export async function uploadStatement(input: {
  file: File;
  bankAccountId: string;
  openingPaise: number;
  closingPaise: number;
}): Promise<Record<string, unknown>> {
  const form = new FormData();
  form.append("bank_account_id", input.bankAccountId);
  form.append("opening_balance_paise", String(input.openingPaise));
  form.append("closing_balance_paise", String(input.closingPaise));
  form.append("file", input.file);
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/v1/bank-statements`, {
      method: "POST",
      credentials: "include",
      body: form,
    });
  } catch {
    throw new ApiFailure(0, { code: "NETWORK", message: "Cannot reach the API. Check that it is running." });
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
    throw new ApiFailure(res.status, error ?? { code: "ERROR", message: `The import failed (${res.status}).` });
  }
  return json as Record<string, unknown>;
}
