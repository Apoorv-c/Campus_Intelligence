"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure, Paged, Session } from "../../../../lib/api";
import {
  APPROVAL_KIND_LABEL,
  ApprovalItem,
  approvalTone,
  formatDateTime,
  formatPaise,
} from "../../../../lib/finance";

export default function FinanceApprovalsPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [status, setStatus] = useState("pending");
  const [items, setItems] = useState<ApprovalItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [rowError, setRowError] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  const canDecide =
    (session?.permissions.includes("finance.approve_refund") ?? false) ||
    (session?.permissions.includes("finance.approve_waiver") ?? false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const data = await api<Paged<ApprovalItem>>(`/approvals?page_size=50&status=${status}`);
      setItems(data.items);
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Cannot load the approval queue.");
      setItems([]);
    }
  }, [status]);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => undefined);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide(id: string, decision: "approve" | "reject") {
    setBusyId(id);
    setRowError({});
    setMessage(null);
    try {
      const body: Record<string, unknown> = { decision };
      const note = (notes[id] ?? "").trim();
      if (note) body.note = note;
      const result = await api<{ item: ApprovalItem }>(`/approvals/${id}/decision`, { method: "POST", body });
      setMessage(
        `${APPROVAL_KIND_LABEL[result.item.kind] ?? result.item.kind} ${result.item.status} for ${
          result.item.student_name ?? "the student"
        } (${formatPaise(result.item.amount_paise)}).`,
      );
      await load();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setRowError({ [id]: err.message });
        if (err.code === "SELF_APPROVAL") {
          setMessage(null);
        }
      } else {
        setRowError({ [id]: "Cannot decide this request." });
      }
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Finance approvals</h1>
          <p className="mt-1 text-sm text-slate-600">
            Refunds and waivers for the finance head. Two people are needed: the person who asked cannot approve.
            Each decision goes to the audit log.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <Link href="/finance" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Payment matching
          </Link>
          <Link href="/finance/ledger" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Student ledger
          </Link>
        </div>
      </header>

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}
      {message && (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900">
          {message}
        </p>
      )}

      <div className="flex flex-wrap items-end gap-3">
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Show</span>
          <select className="input mt-1" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="pending">Pending</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="all">All</option>
          </select>
        </label>
      </div>

      {!items && <p className="text-sm text-slate-600">Loading the approval queue...</p>}
      {items && items.length === 0 && (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          {status === "pending"
            ? "No request is waiting for a decision."
            : "No request in this list."}
        </p>
      )}

      {items && items.length > 0 && (
        <div className="space-y-3">
          {items.map((item) => (
            <article key={item.id} className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2 text-base font-semibold text-slate-900">
                    {APPROVAL_KIND_LABEL[item.kind] ?? item.kind} · {formatPaise(item.amount_paise)}
                    <span className={`rounded-full border px-2 py-0.5 text-xs font-normal ${approvalTone(item.status)}`}>
                      {item.status}
                    </span>
                  </p>
                  <p className="mt-0.5 break-words text-sm text-slate-700">
                    {item.student_name} ({item.student_no})
                    {item.application_no ? ` · ${item.application_no}` : ""}
                    {item.instalment_label ? ` · ${item.instalment_label}` : ""}
                  </p>
                  <p className="mt-1 break-words text-sm text-slate-600">Reason: {item.reason}</p>
                  <p className="mt-1 text-xs text-slate-500">
                    Asked by {item.requested_by_name ?? "unknown"} on {formatDateTime(item.created_at)}
                    {item.decided_at
                      ? ` · decided by ${item.decided_by_name ?? "unknown"} on ${formatDateTime(item.decided_at)}`
                      : ""}
                    {item.decision_note ? ` · note: ${item.decision_note}` : ""}
                  </p>
                </div>
              </div>

              {item.status === "pending" && canDecide && (
                <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
                  <label className="block min-w-[220px] flex-1 text-sm">
                    <span className="font-medium text-slate-700">Note (optional)</span>
                    <input
                      className="input mt-1"
                      value={notes[item.id] ?? ""}
                      onChange={(e) => setNotes({ ...notes, [item.id]: e.target.value })}
                      placeholder="Checked the transfer"
                    />
                  </label>
                  <button
                    type="button"
                    disabled={busyId === item.id}
                    onClick={() => void decide(item.id, "approve")}
                    className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    disabled={busyId === item.id}
                    onClick={() => void decide(item.id, "reject")}
                    className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                  >
                    Reject
                  </button>
                </div>
              )}
              {item.status === "pending" && !canDecide && (
                <p className="mt-3 border-t border-slate-100 pt-3 text-xs text-slate-500">
                  Only the finance head can approve a refund or a waiver. The accounts officer who asked cannot
                  approve it.
                </p>
              )}
              {rowError[item.id] && (
                <p role="alert" className="mt-2 rounded-md border border-red-200 bg-red-50 p-2 text-sm text-red-800">
                  {rowError[item.id]}
                </p>
              )}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
