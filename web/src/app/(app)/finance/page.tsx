"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { api, ApiFailure, Paged, Session } from "../../../lib/api";
import {
  BankAccount,
  Candidate,
  CandidatesResponse,
  FinanceOverview,
  Ledger,
  PaymentItem,
  ReceiptItem,
  StudentOption,
  formatDate,
  formatDateTime,
  formatPaise,
  paymentTone,
  postAllocation,
  rupeesToPaise,
  uploadStatement,
} from "../../../lib/finance";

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

function balancePaise(raw: string): number | null {
  const clean = raw.replace(/,/g, "").replace(/₹/g, "").trim();
  if (!/^\d+(\.\d{1,2})?$/.test(clean)) return null;
  const [whole, fraction = ""] = clean.split(".");
  return Number(whole) * 100 + Number((fraction + "00").slice(0, 2));
}

function Card({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="text-xl font-semibold text-slate-900">{value}</p>
      {note && <p className="text-xs text-slate-500">{note}</p>}
    </div>
  );
}

export default function FinancePage() {
  const [session, setSession] = useState<Session | null>(null);
  const [overview, setOverview] = useState<FinanceOverview | null>(null);
  const [accounts, setAccounts] = useState<BankAccount[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionFields, setActionFields] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  // Import form
  const [importForm, setImportForm] = useState({
    bank_account_id: "",
    opening: "500000.00",
    closing: "",
  });
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importFields, setImportFields] = useState<Record<string, string>>({});
  const [importResult, setImportResult] = useState<Record<string, unknown> | null>(null);

  // Payments queue
  const [statusFilter, setStatusFilter] = useState("unmatched");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [payments, setPayments] = useState<PaymentItem[] | null>(null);
  const [receipts, setReceipts] = useState<ReceiptItem[] | null>(null);

  // Three columns: selected bank line, candidates, fee plan
  const [selected, setSelected] = useState<PaymentItem | null>(null);
  const [candidates, setCandidates] = useState<CandidatesResponse | null>(null);
  const [candidatesError, setCandidatesError] = useState<string | null>(null);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [target, setTarget] = useState<{ studentId: string | null; applicationId: string; name: string; applicationNo: string } | null>(null);
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [note, setNote] = useState("");
  const [splitAmounts, setSplitAmounts] = useState<Record<string, string>>({});
  const [creditAmount, setCreditAmount] = useState("");
  const [notFeeReason, setNotFeeReason] = useState("");
  const [studentQuery, setStudentQuery] = useState("");
  const [studentResults, setStudentResults] = useState<StudentOption[]>([]);

  const canImport = session?.permissions.includes("finance.import") ?? false;
  const canMatch = session?.permissions.includes("finance.allocate") ?? false;

  const loadOverview = useCallback(async () => {
    try {
      setOverview(await api<FinanceOverview>("/finance/overview"));
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Cannot load the finance overview.");
    }
  }, []);

  const loadOptions = useCallback(async () => {
    try {
      const [a, r] = await Promise.all([
        api<{ items: BankAccount[] }>("/bank-accounts"),
        api<Paged<ReceiptItem>>("/receipts?page_size=10"),
      ]);
      setAccounts(a.items);
      setImportForm((f) => ({ ...f, bank_account_id: f.bank_account_id || a.items[0]?.id || "" }));
      setReceipts(r.items);
    } catch {
      setAccounts([]);
    }
  }, []);

  const loadPayments = useCallback(async () => {
    setError(null);
    try {
      const params = new URLSearchParams({ page_size: "25" });
      if (statusFilter) params.set("status", statusFilter);
      if (search) params.set("q", search);
      const data = await api<Paged<PaymentItem>>(`/payments?${params.toString()}`);
      setPayments(data.items);
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Cannot load bank lines.");
      setPayments([]);
    }
  }, [statusFilter, search]);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => undefined);
    void loadOverview();
    void loadOptions();
  }, [loadOverview, loadOptions]);

  useEffect(() => {
    void loadPayments();
  }, [loadPayments]);

  async function loadLedger(studentId: string) {
    try {
      setLedger(await api<Ledger>(`/finance/students/${studentId}/ledger`));
    } catch (err) {
      setLedger(null);
      setActionError(err instanceof ApiFailure ? err.message : "Cannot load the fee plan.");
    }
  }

  async function loadCandidates(paymentId: string) {
    setCandidates(null);
    setCandidatesError(null);
    setCandidatesLoading(true);
    try {
      const data = await api<CandidatesResponse>(`/payments/${paymentId}/candidates`);
      setCandidates(data);
      const first = data.candidates[0];
      if (first) {
        setTarget({
          studentId: first.student_id,
          applicationId: first.application_id,
          name: first.name,
          applicationNo: first.application_no,
        });
        if (first.student_id) {
          await loadLedger(first.student_id);
        } else {
          setLedger(null);
        }
      } else {
        setTarget(null);
        setLedger(null);
      }
    } catch (err) {
      if (err instanceof ApiFailure) {
        setCandidatesError(err.message);
      } else {
        setCandidatesError("Cannot score candidates.");
      }
      setLedger(null);
    } finally {
      setCandidatesLoading(false);
    }
  }

  async function selectPayment(payment: PaymentItem) {
    setSelected(payment);
    setTarget(null);
    setLedger(null);
    setSplitAmounts({});
    setCreditAmount("");
    setNote("");
    setNotFeeReason("");
    setActionError(null);
    setActionFields({});
    setMessage(null);
    await loadCandidates(payment.id);
  }

  async function refreshAfterAction() {
    await Promise.all([loadOverview(), loadPayments()]);
    try {
      setReceipts((await api<Paged<ReceiptItem>>("/receipts?page_size=10")).items);
    } catch {
      // Keep the old list.
    }
    if (selected) {
      await loadCandidates(selected.id);
    }
  }

  async function submitImport(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setImportFields({});
    setImportResult(null);
    setError(null);
    try {
      const opening = balancePaise(importForm.opening);
      const closing = balancePaise(importForm.closing);
      const fields: Record<string, string> = {};
      if (!importForm.bank_account_id) fields.bank_account_id = "Choose the bank account.";
      if (opening === null) fields.opening = "Use rupees like 500000.00.";
      if (closing === null) fields.closing = "Use the closing balance from the statement.";
      if (!importFile) fields.file = "Choose the statement CSV.";
      if (Object.keys(fields).length > 0 || opening === null || closing === null || !importFile) {
        setImportFields(fields);
        return;
      }
      const result = await uploadStatement({
        file: importFile,
        bankAccountId: importForm.bank_account_id,
        openingPaise: opening,
        closingPaise: closing,
      });
      setImportResult(result);
      setImportFile(null);
      await loadOverview();
      await loadPayments();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setError(err.code === "TOTAL_MISMATCH" || err.code === "BAD_ROW" ? err.message : err.message);
        setImportFields(err.fields);
      } else {
        setError("Cannot import the statement.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function matchTo(targetStudentId: string | null, applicationId: string) {
    if (!selected) return;
    setBusy(true);
    setActionError(null);
    setActionFields({});
    setMessage(null);
    try {
      const body: Record<string, unknown> = {};
      if (targetStudentId) body.student_id = targetStudentId;
      else body.application_id = applicationId;
      if (note.trim()) body.note = note.trim();
      const result = await postAllocation(selected.id, body);
      const receiptText = result.receipts.map((r) => `${r.receipt_no} (${r.student_no})`).join(", ");
      setMessage(
        `${result.auto ? "Matched" : "Matched"}: receipt ${receiptText} created for ${formatPaise(
          result.payment.amount_paise,
        )}. ${result.events.length > 0 ? `Events: ${result.events.join(", ")}.` : ""}`.trim(),
      );
      await refreshAfterAction();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setActionError(err.message);
        setActionFields(err.fields);
      } else {
        setActionError("Cannot allocate this payment.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitSplit() {
    if (!selected || !target) return;
    const allocations: { instalment_id: string; amount_paise: number }[] = [];
    for (const [instalmentId, raw] of Object.entries(splitAmounts)) {
      if (!raw.trim()) continue;
      const paise = rupeesToPaise(raw);
      if (paise === null) {
        setActionError("Use whole rupees or rupees with 2 decimals for each part.");
        return;
      }
      allocations.push({ instalment_id: instalmentId, amount_paise: paise });
    }
    const credit: { student_id: string; amount_paise: number }[] = [];
    if (creditAmount.trim() && target.studentId) {
      const paise = rupeesToPaise(creditAmount);
      if (paise === null) {
        setActionError("Use a valid amount for the credit.");
        return;
      }
      credit.push({ student_id: target.studentId, amount_paise: paise });
    }
    if (allocations.length === 0 && credit.length === 0) {
      setActionError("Type an amount beside an instalment, or a credit amount, for the split.");
      return;
    }
    setBusy(true);
    setActionError(null);
    setActionFields({});
    setMessage(null);
    try {
      const body: Record<string, unknown> = { allocations, note: note.trim() || undefined };
      if (credit.length > 0) body.credit = credit;
      const result = await postAllocation(selected.id, body);
      const receiptText = result.receipts.map((r) => r.receipt_no).join(", ");
      setMessage(
        `Split saved. Receipts: ${receiptText}. Payment status: ${result.payment.status_label}.`,
      );
      setSplitAmounts({});
      setCreditAmount("");
      await refreshAfterAction();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setActionError(err.message);
        setActionFields(err.fields);
      } else {
        setActionError("Cannot save the split.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function markNotAFee() {
    if (!selected) return;
    if (notFeeReason.trim().length < 3) {
      setActionError("Add a reason of 3 to 200 characters.");
      return;
    }
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      await api(`/payments/${selected.id}/not-a-fee`, {
        method: "POST",
        body: { reason: notFeeReason.trim() },
      });
      setMessage("Marked as not a fee. The line stays visible.");
      await refreshAfterAction();
    } catch (err) {
      setActionError(err instanceof ApiFailure ? err.message : "Cannot mark this line.");
    } finally {
      setBusy(false);
    }
  }

  async function searchStudents() {
    try {
      const q = studentQuery.trim();
      const data = await api<{ items: StudentOption[] }>(`/finance/students?q=${encodeURIComponent(q)}`);
      setStudentResults(data.items.slice(0, 8));
    } catch {
      setStudentResults([]);
    }
  }

  const payment = selected;
  const lineCandidates: Candidate[] = candidates?.candidates ?? [];
  const remaining = payment ? payment.amount_paise - (candidates?.payment.allocated_paise ?? 0) : 0;
  const splitTotal = useMemo(() => {
    let total = 0;
    for (const raw of Object.values(splitAmounts)) {
      const paise = rupeesToPaise(raw);
      if (paise) total += paise;
    }
    const credit = rupeesToPaise(creditAmount);
    if (credit) total += credit;
    return total;
  }, [splitAmounts, creditAmount]);

  return (
    <section className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Campus Finance</h1>
          <p className="mt-1 text-sm text-slate-600">
            Import the bank statement, read the candidates with reasons, then match, split or mark not a fee.
            Every receipt is saved; nothing is deleted.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <Link href="/finance/ledger" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Student ledger
          </Link>
          <Link href="/finance/approvals" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Finance approvals
          </Link>
          <a href="/api/v1/finance/journal.csv" className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50">
            Journal CSV
          </a>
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

      {overview && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Card label="In queue" value={String(overview.queue)} note={formatPaise(overview.unmatched_paise)} />
          <Card label="Matched" value={String(overview.matched)} />
          <Card label="Not a fee" value={String(overview.not_fee)} />
          <Card label="Fees received" value={formatPaise(overview.received_paise)} />
          <Card label="Credit kept" value={formatPaise(overview.credit_paise)} />
          <Card label="Pending approvals" value={String(overview.pending_approvals)} />
        </div>
      )}

      {overview && (
        <p className="text-xs text-slate-500">
          Formula {overview.match_formula}: amount 40, reference 30, name 20, date 10. Auto match only at{" "}
          {overview.auto_match_from} or more and no other candidate within {overview.auto_match_margin} points.
          {overview.last_statement
            ? ` Last import ${formatDateTime(overview.last_statement.created_at)}: ${overview.last_statement.lines} lines, ${overview.last_statement.new} new, ${overview.last_statement.already_known} already known, ${overview.last_statement.matched} matched, ${overview.last_statement.in_queue} in queue.`
            : " No statement imported yet."}
        </p>
      )}

      {canImport && (
        <form onSubmit={submitImport} className="rounded-xl border border-slate-200 bg-white p-4">
          <h2 className="text-base font-semibold text-slate-900">Import bank statement (CSV)</h2>
          <p className="mt-1 text-xs text-slate-500">
            Header: value_date, direction, amount, bank_reference, narration. The file is checked first:
            opening + credits − debits = closing. A mismatch refuses the whole file. A known bank reference is skipped.
            Demo file: run <code className="rounded bg-slate-100 px-1">python -m app.mock_bank --out sample_data</code>{" "}
            in the api folder (keep the truth file apart).
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="Bank account" error={importFields.bank_account_id}>
              <select
                className="input mt-1"
                value={importForm.bank_account_id}
                onChange={(e) => setImportForm({ ...importForm, bank_account_id: e.target.value })}
              >
                <option value="">Choose an account</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name} · {a.account_number}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Opening balance (₹)" error={importFields.opening}>
              <input
                className="input mt-1"
                value={importForm.opening}
                onChange={(e) => setImportForm({ ...importForm, opening: e.target.value })}
                placeholder="500000.00"
              />
            </Field>
            <Field label="Closing balance (₹)" error={importFields.closing}>
              <input
                className="input mt-1"
                value={importForm.closing}
                onChange={(e) => setImportForm({ ...importForm, closing: e.target.value })}
                placeholder="From the statement"
              />
            </Field>
            <Field label="Statement CSV" error={importFields.file}>
              <input
                type="file"
                accept=".csv,text/csv"
                className="mt-1 block w-full text-sm text-slate-700"
                onChange={(e) => setImportFile(e.target.files?.[0] ?? null)}
              />
            </Field>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="mt-3 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            {busy ? "Checking and importing..." : "Import statement"}
          </button>
          {importResult && (
            <p className="mt-3 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900">
              Imported {String(importResult.lines)} lines: {String(importResult.new)} new,{" "}
              {String(importResult.already_known)} already known, {String(importResult.matched)} matched
              automatically, {String(importResult.in_queue)} in the queue.
            </p>
          )}
        </form>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Payment matching (CI-S3)</h2>
            <p className="text-xs text-slate-500">
              Three columns: bank lines, candidates with reasons, the fee plan. Match uses earliest due first.
            </p>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setSearch(searchInput);
            }}
            className="flex flex-wrap items-end gap-2"
          >
            <Field label="Status">
              <select className="input mt-1" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="unmatched">In queue</option>
                <option value="partly_allocated">Partly allocated</option>
                <option value="matched">Matched</option>
                <option value="not_fee">Not a fee</option>
                <option value="">All</option>
              </select>
            </Field>
            <Field label="Search narration or reference">
              <input
                className="input mt-1"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="SANJAY or 634412098871"
              />
            </Field>
            <button type="submit" className="rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50">
              Apply
            </button>
          </form>
        </div>

        <div className="mt-4 grid gap-4 lg:grid-cols-3">
          {/* Column 1: bank lines */}
          <div className="min-w-0 rounded-lg border border-slate-200">
            <p className="border-b border-slate-200 bg-slate-50 px-3 py-2 text-sm font-medium text-slate-700">
              Bank lines
            </p>
            {!payments && <p className="p-3 text-sm text-slate-600">Loading bank lines...</p>}
            {payments && payments.length === 0 && (
              <p className="p-3 text-sm text-slate-600">
                {statusFilter === "unmatched"
                  ? "All payments are matched. Change the status filter to see the others."
                  : "No bank lines here yet. Import a statement first."}
              </p>
            )}
            <ul className="max-h-[520px] divide-y divide-slate-100 overflow-y-auto">
              {(payments ?? []).map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    onClick={() => void selectPayment(p)}
                    className={`block w-full px-3 py-2 text-left text-sm hover:bg-slate-50 ${
                      selected?.id === p.id ? "bg-slate-100" : ""
                    }`}
                  >
                    <span className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium text-slate-900">{formatPaise(p.amount_paise)}</span>
                      <span className={`rounded-full border px-2 py-0.5 text-xs ${paymentTone(p.status)}`}>
                        {p.status_label}
                      </span>
                    </span>
                    <span className="mt-0.5 block break-words text-xs text-slate-600">{p.narration || "—"}</span>
                    <span className="mt-0.5 block text-xs text-slate-500">
                      {formatDate(p.value_date)} · ref {p.bank_reference}
                      {p.match_score !== null ? ` · score ${p.match_score}` : ""}
                      {p.allocated_paise ? ` · allocated ${formatPaise(p.allocated_paise)}` : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>

          {/* Column 2: candidates with reasons */}
          <div className="min-w-0 rounded-lg border border-slate-200">
            <p className="border-b border-slate-200 bg-slate-50 px-3 py-2 text-sm font-medium text-slate-700">
              Candidates with reasons
            </p>
            {!payment && <p className="p-3 text-sm text-slate-600">Choose a bank line on the left.</p>}
            {payment && candidatesLoading && <p className="p-3 text-sm text-slate-600">Scoring lines...</p>}
            {payment && candidatesError && !candidatesLoading && (
              <p role="alert" className="m-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                {candidatesError}
              </p>
            )}
            {payment && candidates && !candidatesLoading && (
              <div className="space-y-3 p-3">
                {candidates.auto.matched ? (
                  <p className="rounded-md border border-emerald-200 bg-emerald-50 p-2 text-xs text-emerald-900">
                    Auto match rule met: score {candidates.auto.score} with no other candidate within{" "}
                    {candidates.automatic_margin} points.
                  </p>
                ) : (
                  <p className="rounded-md border border-slate-200 bg-slate-50 p-2 text-xs text-slate-600">
                    No automatic match. The rule needs {candidates.automatic_from} points or more and no other
                    candidate within {candidates.automatic_margin} points. You decide.
                  </p>
                )}
                {lineCandidates.length === 0 && (
                  <p className="text-sm text-slate-600">No open instalment to score. Check the fee plans.</p>
                )}
                {lineCandidates.map((c) => {
                  const active = target?.applicationId === c.application_id;
                  return (
                    <div
                      key={`${c.application_id}-${c.instalment_id}`}
                      className={`rounded-md border p-3 text-sm ${active ? "border-slate-900" : "border-slate-200"}`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            setTarget({
                              studentId: c.student_id,
                              applicationId: c.application_id,
                              name: c.name,
                              applicationNo: c.application_no,
                            });
                            if (c.student_id) void loadLedger(c.student_id);
                            else setLedger(null);
                          }}
                          className="font-medium text-slate-900 underline"
                        >
                          {c.name}
                        </button>
                        <span className="rounded-full bg-slate-900 px-2 py-0.5 text-xs font-semibold text-white">
                          {c.score} points
                        </span>
                      </div>
                      <p className="mt-0.5 text-xs text-slate-500">
                        {c.application_no}
                        {c.student_no ? ` · ${c.student_no}` : " · accepted, not enrolled yet"} · {c.instalment_label} ·{" "}
                        {formatPaise(c.amount_due_paise)} due on {formatDate(c.due_on)}
                      </p>
                      <ul className="mt-2 space-y-1 text-xs text-slate-700">
                        <li>
                          <strong>Amount {c.reasons.amount}</strong> · {c.reason_text.amount}
                        </li>
                        <li>
                          <strong>Reference {c.reasons.reference}</strong> · {c.reason_text.reference}
                        </li>
                        <li>
                          <strong>Name {c.reasons.name}</strong> · {c.reason_text.name}
                        </li>
                        <li>
                          <strong>Date {c.reasons.date}</strong> · {c.reason_text.date}
                        </li>
                      </ul>
                      {canMatch && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void matchTo(c.student_id, c.application_id)}
                          className="mt-2 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                        >
                          {c.student_id ? "Match to this student" : "Match to this applicant"}
                        </button>
                      )}
                    </div>
                  );
                })}

                {canMatch && (
                  <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                    <p className="text-xs font-medium text-slate-700">Search another student</p>
                    <div className="mt-1 flex gap-2">
                      <input
                        className="input"
                        value={studentQuery}
                        onChange={(e) => setStudentQuery(e.target.value)}
                        placeholder="Name, student no or application no"
                      />
                      <button
                        type="button"
                        onClick={() => void searchStudents()}
                        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100"
                      >
                        Search
                      </button>
                    </div>
                    {studentResults.length > 0 && (
                      <ul className="mt-2 space-y-1">
                        {studentResults.map((s) => (
                          <li key={`${s.application_no}-${s.fee_plan_id}`} className="flex flex-wrap items-center justify-between gap-2 text-xs">
                            <button
                              type="button"
                              className="text-left text-slate-800 underline"
                              onClick={() => {
                                setTarget({
                                  studentId: s.student_id,
                                  applicationId: s.application_id ?? "",
                                  name: s.full_name,
                                  applicationNo: s.application_no,
                                });
                                if (s.student_id) void loadLedger(s.student_id);
                                else setLedger(null);
                              }}
                            >
                              {s.full_name} · {s.student_no ?? `${s.application_no} (accepted)`} · due{" "}
                              {formatPaise(s.due_paise)}
                            </button>
                            <button
                              type="button"
                              disabled={busy || (!s.student_id && !s.application_id)}
                              onClick={() =>
                                void matchTo(s.student_id, s.application_id ?? "")
                              }
                              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                            >
                              Match
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}

                {canMatch && (
                  <div className="rounded-md border border-slate-200 p-3">
                    <p className="text-xs font-medium text-slate-700">Not a fee</p>
                    <div className="mt-1 flex flex-wrap gap-2">
                      <input
                        className="input flex-1"
                        value={notFeeReason}
                        onChange={(e) => setNotFeeReason(e.target.value)}
                        placeholder="Reason, for example: shop payment"
                      />
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void markNotAFee()}
                        className="rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                      >
                        Not a fee
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Column 3: fee plan and actions */}
          <div className="min-w-0 rounded-lg border border-slate-200">
            <p className="border-b border-slate-200 bg-slate-50 px-3 py-2 text-sm font-medium text-slate-700">
              Fee plan
            </p>
            {!target && <p className="p-3 text-sm text-slate-600">Choose a candidate or search a student.</p>}
            {target && !ledger && (
              <div className="space-y-2 p-3 text-sm">
                <p className="font-medium text-slate-900">
                  {target.name} · {target.applicationNo}
                </p>
                <p className="text-xs text-slate-600">
                  Accepted applicant, not enrolled yet. Match the first instalment in full to make the one
                  student record and the events. The fee plan shows here after that.
                </p>
              </div>
            )}
            {target && ledger && (
              <div className="space-y-3 p-3 text-sm">
                <div>
                  <p className="font-medium text-slate-900">
                    {ledger.student.full_name} · {ledger.student.student_no}
                  </p>
                  <p className="text-xs text-slate-500">{ledger.plan.name}</p>
                </div>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="rounded-md bg-slate-50 p-2">
                    <p className="text-slate-500">Payable</p>
                    <p className="font-semibold text-slate-900">{formatPaise(ledger.plan.total_paise)}</p>
                  </div>
                  <div className="rounded-md bg-slate-50 p-2">
                    <p className="text-slate-500">Due now</p>
                    <p className="font-semibold text-slate-900">{formatPaise(ledger.summary.due_paise)}</p>
                  </div>
                  <div className="rounded-md bg-slate-50 p-2">
                    <p className="text-slate-500">Scholarship</p>
                    <p className="font-semibold text-slate-900">{formatPaise(ledger.plan.scholarship_paise)}</p>
                  </div>
                  <div className="rounded-md bg-slate-50 p-2">
                    <p className="text-slate-500">Credit kept</p>
                    <p className="font-semibold text-slate-900">{formatPaise(ledger.summary.credit_paise)}</p>
                  </div>
                </div>
                {ledger.plan.fee_heads.length > 0 && (
                  <ul className="text-xs text-slate-600">
                    {ledger.plan.fee_heads.map((h) => (
                      <li key={h.code} className="flex justify-between gap-2">
                        <span>
                          {h.label}
                          {h.refundable ? " (refundable)" : ""}
                        </span>
                        <span>{formatPaise(h.amount_paise)}</span>
                      </li>
                    ))}
                    <li className="flex justify-between gap-2 border-t border-slate-200 pt-1 font-medium text-slate-800">
                      <span>Less scholarship</span>
                      <span>−{formatPaise(ledger.plan.scholarship_paise)}</span>
                    </li>
                  </ul>
                )}

                <div className="space-y-2">
                  {ledger.plan.instalments.map((i) => (
                    <div key={i.id} className="rounded-md border border-slate-200 p-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-medium text-slate-800">
                          {i.sequence}. {i.label}
                        </span>
                        <span className="text-slate-600">{formatPaise(i.amount_paise)}</span>
                      </div>
                      <p className="text-slate-500">
                        due {formatDate(i.due_on)} · paid {formatPaise(i.paid_paise)} · due amount{" "}
                        {formatPaise(i.due_paise)} · {i.status}
                      </p>
                      {canMatch && i.due_paise > 0 && (
                        <label className="mt-1 block">
                          <span className="text-slate-500">Allocate (₹)</span>
                          <input
                            className="input mt-0.5"
                            value={splitAmounts[i.id] ?? ""}
                            onChange={(e) => setSplitAmounts({ ...splitAmounts, [i.id]: e.target.value })}
                            placeholder="0"
                          />
                        </label>
                      )}
                    </div>
                  ))}
                </div>

                {canMatch && (
                  <div className="space-y-2">
                    {target.studentId && (
                      <Field label="Keep extra as credit (₹)">
                        <input
                          className="input mt-1"
                          value={creditAmount}
                          onChange={(e) => setCreditAmount(e.target.value)}
                          placeholder="0"
                        />
                      </Field>
                    )}
                    <Field label="Note">
                      <input
                        className="input mt-1"
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                        placeholder="Called registered number, last 4 digits agree"
                      />
                    </Field>
                    {payment && (
                      <p className="text-xs text-slate-600">
                        Line amount {formatPaise(payment.amount_paise)} · left{" "}
                        {formatPaise(Math.max(0, remaining))} · split total {formatPaise(splitTotal)}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy || !target.studentId}
                        onClick={() => void submitSplit()}
                        className="rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                      >
                        Split / allocate lines
                      </button>
                      {target.studentId && (
                        <Link
                          href={`/finance/ledger?student_id=${target.studentId}`}
                          className="rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
                        >
                          Open ledger
                        </Link>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
            {actionError && (
              <div role="alert" className="m-3 rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800">
                <p className="break-words">{actionError}</p>
                {Object.keys(actionFields).length > 0 && (
                  <ul className="mt-1 list-disc pl-4">
                    {Object.entries(actionFields).map(([k, v]) => (
                      <li key={k} className="break-words">
                        {k}: {v}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="text-base font-semibold text-slate-900">Recent receipts</h2>
        {!receipts && <p className="mt-2 text-sm text-slate-600">Loading receipts...</p>}
        {receipts && receipts.length === 0 && (
          <p className="mt-2 text-sm text-slate-600">No receipt yet. Match a payment, then the receipt appears here.</p>
        )}
        {receipts && receipts.length > 0 && (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[620px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr>
                  <th className="py-1 pr-3">Receipt</th>
                  <th className="py-1 pr-3">Date</th>
                  <th className="py-1 pr-3">Student</th>
                  <th className="py-1 pr-3">Amount</th>
                  <th className="py-1">PDF</th>
                </tr>
              </thead>
              <tbody>
                {receipts.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100">
                    <td className="py-1.5 pr-3 font-medium text-slate-900">{r.receipt_no}</td>
                    <td className="py-1.5 pr-3 text-slate-600">{formatDate(r.issued_on)}</td>
                    <td className="py-1.5 pr-3 text-slate-700">
                      {r.student_name} ({r.student_no})
                    </td>
                    <td className="py-1.5 pr-3">{formatPaise(r.amount_paise)}</td>
                    <td className="py-1.5">
                      <a
                        href={`/api/v1/receipts/${r.id}/pdf`}
                        target="_blank"
                        rel="noreferrer"
                        className="text-slate-700 underline"
                      >
                        Open PDF
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
