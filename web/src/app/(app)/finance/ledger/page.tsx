"use client";

import Link from "next/link";
import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

import { api, ApiFailure, Session } from "../../../../lib/api";
import {
  Ledger,
  StudentOption,
  formatDate,
  formatPaise,
  ledgerTone,
  rupeesToPaise,
} from "../../../../lib/finance";

function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block text-sm">
      <span className="font-medium text-slate-700">{label}</span>
      {children}
      {hint && !error && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
      {error && <span className="mt-1 block text-xs text-red-700">{error}</span>}
    </label>
  );
}

function LedgerInner() {
  const searchParams = useSearchParams();
  const initialId = searchParams.get("student_id");
  const [session, setSession] = useState<Session | null>(null);
  const [query, setQuery] = useState("");
  const [students, setStudents] = useState<StudentOption[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialId);
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [refund, setRefund] = useState({ amount: "", reason: "" });
  const [waiver, setWaiver] = useState({ instalment_id: "", amount: "", reason: "" });

  const canRequest = session?.permissions.includes("finance.allocate") ?? false;

  const loadStudents = useCallback(async (q: string) => {
    try {
      const data = await api<{ items: StudentOption[] }>(`/finance/students?q=${encodeURIComponent(q)}`);
      setStudents(data.items);
    } catch {
      setStudents([]);
    }
  }, []);

  const loadLedger = useCallback(async (studentId: string) => {
    setError(null);
    setFormError(null);
    setMessage(null);
    try {
      const data = await api<Ledger>(`/finance/students/${studentId}/ledger`);
      setLedger(data);
      const open = data.plan.instalments.find((i) => i.due_paise > 0);
      setWaiver({ instalment_id: open?.id ?? "", amount: "", reason: "" });
      setRefund({ amount: "", reason: "" });
    } catch (err) {
      setLedger(null);
      setError(err instanceof ApiFailure ? err.message : "Cannot load the ledger.");
    }
  }, []);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => undefined);
  }, []);

  useEffect(() => {
    void loadStudents("");
  }, [loadStudents]);

  useEffect(() => {
    if (initialId) void loadLedger(initialId);
  }, [initialId, loadLedger]);

  async function requestApproval(kind: "refund" | "waiver") {
    if (!ledger) return;
    setBusy(true);
    setFormError(null);
    setMessage(null);
    try {
      if (kind === "refund") {
        const paise = rupeesToPaise(refund.amount);
        if (paise === null) {
          setFormError("Use a rupee amount like 2000 or 2000.50.");
          return;
        }
        if (refund.reason.trim().length < 3) {
          setFormError("Add a reason of 3 to 300 characters.");
          return;
        }
        await api("/approvals", {
          method: "POST",
          body: {
            kind: "refund",
            student_id: ledger.student.id,
            amount_paise: paise,
            reason: refund.reason.trim(),
          },
        });
      } else {
        const paise = rupeesToPaise(waiver.amount);
        if (!waiver.instalment_id) {
          setFormError("Choose the instalment for the waiver.");
          return;
        }
        if (paise === null) {
          setFormError("Use a rupee amount like 1000 or 1000.50.");
          return;
        }
        if (waiver.reason.trim().length < 3) {
          setFormError("Add a reason of 3 to 300 characters.");
          return;
        }
        await api("/approvals", {
          method: "POST",
          body: {
            kind: "waiver",
            student_id: ledger.student.id,
            instalment_id: waiver.instalment_id,
            amount_paise: paise,
            reason: waiver.reason.trim(),
          },
        });
      }
      setMessage(`Request sent to the finance head (${kind}). It needs a second person to approve.`);
      setRefund({ amount: "", reason: "" });
      setWaiver({ ...waiver, amount: "", reason: "" });
    } catch (err) {
      setFormError(err instanceof ApiFailure ? err.message : "Cannot send the request.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Student ledger</h1>
          <p className="mt-1 text-sm text-slate-600">
            Fee plan, instalments, payments, reversals, credits, waivers and refunds. The running balance shows
            what the student still owes (due minus credit).
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <Link href="/finance" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Payment matching
          </Link>
          <Link href="/finance/approvals" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Finance approvals
          </Link>
        </div>
      </header>

      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void loadStudents(query.trim());
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <Field label="Search student">
            <input
              className="input mt-1"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Riya Verma, STU-26-0001 or APP-2026-0187"
            />
          </Field>
          <button
            type="submit"
            className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Search
          </button>
        </form>
        {students.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">No student with a fee plan yet.</p>
        ) : (
          <ul className="mt-3 flex flex-wrap gap-2">
            {students.map((s) => (
              <li key={`${s.application_no}-${s.fee_plan_id}`}>
                <button
                  type="button"
                  onClick={() => {
                    if (!s.student_id) {
                      setSelectedId(null);
                      setLedger(null);
                      setError("This applicant is accepted but not enrolled yet. The student ledger starts after the first instalment is paid.");
                      return;
                    }
                    setSelectedId(s.student_id);
                    void loadLedger(s.student_id);
                  }}
                  className={`rounded-md border px-3 py-1.5 text-left text-sm hover:bg-slate-50 ${
                    selectedId === s.student_id ? "border-slate-900 text-slate-900" : "border-slate-300 text-slate-700"
                  }`}
                >
                  {s.full_name}
                  <span className="block text-xs text-slate-500">
                    {s.student_no ?? `${s.application_no} (accepted)`} · due {formatPaise(s.due_paise)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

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
      {!ledger && !error && (
        <p className="text-sm text-slate-600">Choose a student to see the fee plan and the ledger.</p>
      )}

      {ledger && (
        <>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-semibold text-slate-900">
              {ledger.student.full_name} · {ledger.student.student_no}
            </h2>
            <p className="text-xs text-slate-500">{ledger.plan.name}</p>
            <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs text-slate-500">Fee heads</p>
                <p className="text-lg font-semibold text-slate-900">{formatPaise(ledger.summary.gross_paise)}</p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs text-slate-500">Scholarship</p>
                <p className="text-lg font-semibold text-slate-900">−{formatPaise(ledger.summary.scholarship_paise)}</p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs text-slate-500">Payable</p>
                <p className="text-lg font-semibold text-slate-900">{formatPaise(ledger.summary.total_paise)}</p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs text-slate-500">Due now</p>
                <p className="text-lg font-semibold text-slate-900">{formatPaise(ledger.summary.due_paise)}</p>
              </div>
            </div>
            <p className="mt-2 text-sm text-slate-700">
              Credit kept in the account: <strong>{formatPaise(ledger.summary.credit_paise)}</strong>
              {" · "}Paid {formatPaise(ledger.summary.paid_paise)}
              {" · "}Waived {formatPaise(ledger.summary.waived_paise)}
              {" · "}Refunded {formatPaise(ledger.summary.refunded_paise)}
              {" · "}Reversed {formatPaise(ledger.summary.reversed_paise)}
            </p>
            {ledger.plan.fee_heads.length > 0 && (
              <ul className="mt-3 space-y-1 text-sm text-slate-700">
                {ledger.plan.fee_heads.map((h) => (
                  <li key={h.code} className="flex max-w-md justify-between gap-3">
                    <span>
                      {h.label}
                      {h.refundable ? " (refundable)" : ""}
                    </span>
                    <span>{formatPaise(h.amount_paise)}</span>
                  </li>
                ))}
              </ul>
            )}

            <h3 className="mt-4 text-sm font-semibold text-slate-900">Instalments</h3>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full min-w-[680px] text-left text-sm">
                <thead className="text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-1 pr-3">#</th>
                    <th className="py-1 pr-3">Label</th>
                    <th className="py-1 pr-3">Amount</th>
                    <th className="py-1 pr-3">Due on</th>
                    <th className="py-1 pr-3">Paid</th>
                    <th className="py-1 pr-3">Waived</th>
                    <th className="py-1 pr-3">Due amount</th>
                    <th className="py-1">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {ledger.plan.instalments.map((i) => (
                    <tr key={i.id} className="border-t border-slate-100">
                      <td className="py-1.5 pr-3">{i.sequence}</td>
                      <td className="py-1.5 pr-3 text-slate-700">{i.label}</td>
                      <td className="py-1.5 pr-3">{formatPaise(i.amount_paise)}</td>
                      <td className="py-1.5 pr-3 text-slate-600">{formatDate(i.due_on)}</td>
                      <td className="py-1.5 pr-3">{formatPaise(i.paid_paise)}</td>
                      <td className="py-1.5 pr-3">{formatPaise(i.waived_paise)}</td>
                      <td className="py-1.5 pr-3 font-medium text-slate-900">{formatPaise(i.due_paise)}</td>
                      <td className="py-1.5">
                        <span className={`inline-block rounded-full border px-2 py-0.5 text-xs ${ledgerTone(i.status)}`}>
                          {i.status.replace("_", " ")}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <h3 className="mt-4 text-sm font-semibold text-slate-900">Ledger entries</h3>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full min-w-[720px] text-left text-sm">
                <thead className="text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-1 pr-3">Date</th>
                    <th className="py-1 pr-3">Kind</th>
                    <th className="py-1 pr-3">Description</th>
                    <th className="py-1 pr-3">Reference</th>
                    <th className="py-1 pr-3 text-right">Debit</th>
                    <th className="py-1 pr-3 text-right">Credit</th>
                    <th className="py-1 text-right">Balance</th>
                  </tr>
                </thead>
                <tbody>
                  {ledger.entries.map((e, index) => (
                    <tr key={`${e.date}-${e.kind}-${index}`} className="border-t border-slate-100">
                      <td className="py-1.5 pr-3 text-slate-600">{formatDate(e.date)}</td>
                      <td className="py-1.5 pr-3 text-slate-700 capitalize">{e.kind}</td>
                      <td className="py-1.5 pr-3 text-slate-800">{e.description}</td>
                      <td className="py-1.5 pr-3 text-xs text-slate-500">{e.reference}</td>
                      <td className="py-1.5 pr-3 text-right">{e.debit_paise ? formatPaise(e.debit_paise) : "—"}</td>
                      <td className="py-1.5 pr-3 text-right">{e.credit_paise ? formatPaise(e.credit_paise) : "—"}</td>
                      <td className="py-1.5 text-right font-medium text-slate-900">{formatPaise(e.balance_paise)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {canRequest && (
            <div className="grid gap-4 lg:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h2 className="text-base font-semibold text-slate-900">Request a refund</h2>
                <p className="mt-1 text-xs text-slate-500">
                  Refunds come from the credit balance ({formatPaise(ledger.summary.credit_paise)}). The finance head
                  must approve; the same person cannot do both.
                </p>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <Field label="Amount (₹)">
                    <input
                      className="input mt-1"
                      value={refund.amount}
                      onChange={(e) => setRefund({ ...refund, amount: e.target.value })}
                      placeholder="2000"
                    />
                  </Field>
                  <Field label="Reason">
                    <input
                      className="input mt-1"
                      value={refund.reason}
                      onChange={(e) => setRefund({ ...refund, reason: e.target.value })}
                      placeholder="Extra money paid by guardian"
                    />
                  </Field>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void requestApproval("refund")}
                  className="mt-3 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  Send refund request
                </button>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h2 className="text-base font-semibold text-slate-900">Request a waiver</h2>
                <p className="mt-1 text-xs text-slate-500">
                  A waiver lowers the amount due on one instalment. The finance head must approve.
                </p>
                <div className="mt-3 grid gap-3 sm:grid-cols-3">
                  <Field label="Instalment">
                    <select
                      className="input mt-1"
                      value={waiver.instalment_id}
                      onChange={(e) => setWaiver({ ...waiver, instalment_id: e.target.value })}
                    >
                      <option value="">Choose an instalment</option>
                      {ledger.plan.instalments
                        .filter((i) => i.due_paise > 0)
                        .map((i) => (
                          <option key={i.id} value={i.id}>
                            {i.sequence}. {i.label} · due {formatPaise(i.due_paise)}
                          </option>
                        ))}
                    </select>
                  </Field>
                  <Field label="Amount (₹)">
                    <input
                      className="input mt-1"
                      value={waiver.amount}
                      onChange={(e) => setWaiver({ ...waiver, amount: e.target.value })}
                      placeholder="1000"
                    />
                  </Field>
                  <Field label="Reason">
                    <input
                      className="input mt-1"
                      value={waiver.reason}
                      onChange={(e) => setWaiver({ ...waiver, reason: e.target.value })}
                      placeholder="Staff ward concession"
                    />
                  </Field>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void requestApproval("waiver")}
                  className="mt-3 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  Send waiver request
                </button>
              </div>
            </div>
          )}
          {formError && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {formError}
            </p>
          )}
        </>
      )}
    </section>
  );
}

export default function StudentLedgerPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-600">Loading the student ledger...</p>}>
      <LedgerInner />
    </Suspense>
  );
}
