"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  ApplicationDetail,
  DOC_STATUS_LABEL,
  DocumentItem,
  formatDate,
  formatDateTime,
  statusTone,
  suggestionRows,
  uploadDocument,
} from "../../../../lib/admissions";
import { api, ApiFailure, Session } from "../../../../lib/api";
import { formatPaise } from "../../../../lib/roles";

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
      <div className="mt-2 text-sm text-slate-700">{children}</div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex flex-wrap justify-between gap-x-3 border-b border-slate-100 py-1 last:border-0">
      <span className="shrink-0 text-slate-500">{label}</span>
      <span className="min-w-0 break-words text-right text-slate-900">{value}</span>
    </div>
  );
}

export default function ApplicationPage() {
  const searchParams = useSearchParams();
  const id = searchParams.get("id") ?? "";
  const [session, setSession] = useState<Session | null>(null);
  const [detail, setDetail] = useState<ApplicationDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionCode, setActionCode] = useState<string | null>(null);
  const [actionFields, setActionFields] = useState<Record<string, string>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [docText, setDocText] = useState<Record<string, string>>({});
  const [docMessage, setDocMessage] = useState<Record<string, string>>({});
  const [returnReason, setReturnReason] = useState<Record<string, string>>({});
  const [paymentRef, setPaymentRef] = useState("");
  const [rejectReason, setRejectReason] = useState("");

  const reload = useCallback(async () => {
    try {
      setDetail(await api<ApplicationDetail>(`/admissions/applications/${id}`));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Cannot load the application.");
    }
  }, [id]);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => setSession(null));
    void reload();
  }, [reload]);

  const can = (permission: string) => Boolean(session?.permissions.includes(permission));

  async function act(path: string, body: Record<string, unknown> | undefined, label: string) {
    setBusyKey(label);
    setActionError(null);
    setActionCode(null);
    setActionFields({});
    try {
      const data = await api<ApplicationDetail>(`/admissions/applications/${id}${path}`, {
        method: "POST",
        body: body ?? {},
      });
      setDetail(data);
      setPaymentRef("");
      setRejectReason("");
    } catch (err) {
      if (err instanceof ApiFailure) {
        setActionError(err.message);
        setActionCode(err.code);
        setActionFields(err.fields);
      } else {
        setActionError("The action failed. Try again.");
      }
    } finally {
      setBusyKey(null);
    }
  }

  async function docAction(doc: DocumentItem, action: "verify" | "return") {
    setBusyKey(`${action}-${doc.id}`);
    setActionError(null);
    setActionCode(null);
    setActionFields({});
    try {
      await api(`/admissions/applications/${id}/documents/${doc.id}/${action}`, {
        method: "POST",
        body: action === "return" ? { reason: returnReason[doc.id] ?? "" } : {},
      });
      await reload();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setActionError(err.message);
        setActionCode(err.code);
        setActionFields(err.fields);
      } else {
        setActionError("The document action failed.");
      }
    } finally {
      setBusyKey(null);
    }
  }

  async function upload(docId: string, file: File) {
    setBusyKey(`upload-${docId}`);
    setActionError(null);
    setActionCode(null);
    setActionFields({});
    try {
      await uploadDocument(id, docId, file);
      await reload();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setActionError(err.message);
        setActionCode(err.code);
        setActionFields(err.fields);
      } else {
        setActionError("The upload failed.");
      }
    } finally {
      setBusyKey(null);
    }
  }

  async function suggest(doc: DocumentItem) {
    const text = (docText[doc.id] ?? "").trim();
    if (text.length < 5) {
      setDocMessage((m) => ({ ...m, [doc.id]: "Paste the text on the document first." }));
      return;
    }
    setBusyKey(`suggest-${doc.id}`);
    setDocMessage((m) => ({ ...m, [doc.id]: "" }));
    try {
      await api(`/admissions/applications/${id}/documents/${doc.id}/suggest`, {
        method: "POST",
        body: { document_text: text },
      });
      setDocMessage((m) => ({
        ...m,
        [doc.id]: "Suggestion saved. Check it, then verify or return the document.",
      }));
      await reload();
    } catch (err) {
      const message =
        err instanceof ApiFailure
          ? err.message
          : "The AI helper failed. Type the values by hand.";
      setDocMessage((m) => ({ ...m, [doc.id]: message }));
    } finally {
      setBusyKey(null);
    }
  }

  if (error) {
    return (
      <div className="space-y-3">
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
        <Link className="text-sm text-slate-700 underline" href="/admissions">
          Back to the board
        </Link>
      </div>
    );
  }
  if (!detail) return <p className="text-sm text-slate-600">Loading the application...</p>;

  const item = detail.item;
  const status = item.status;
  const canWrite = can("admissions.write");
  const showReject =
    canWrite && ["draft", "submitted", "recommended", "waiting_list", "offered", "accepted", "offer_expired"].includes(status);
  const canWaitlist = canWrite && ["submitted", "recommended"].includes(status) && detail.seats.free <= 0;

  return (
    <section className="space-y-5">
      <header className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <Link className="text-xs text-slate-600 underline" href="/admissions">
            Back to the board
          </Link>
          <h1 className="mt-1 text-2xl font-semibold text-slate-900">
            {item.application_no} · {item.applicant_name}
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            {item.programme_code} · {item.programme_name} · {item.intake_name} · version {item.version}
          </p>
        </div>
        <span className={`self-start rounded-full border px-3 py-1 text-sm ${statusTone(status)}`}>
          {item.status_label}
        </span>
      </header>

      {actionError && (
        <div role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          <p>
            {actionError}
            {actionCode ? ` (${actionCode})` : ""}
          </p>
          {Object.keys(actionFields).length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-xs">
              {Object.entries(actionFields).map(([key, value]) => (
                <li key={key}>
                  {key}: {value}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {detail.waiting_list?.suggested && (
        <p className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {detail.waiting_list.message}
        </p>
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <div className="min-w-0 space-y-5">
          <Card title="Applicant details">
            <Row label="Mobile" value={item.mobile} />
            <Row label="Email" value={item.email ?? "—"} />
            <Row label="Date of birth" value={formatDate(item.date_of_birth)} />
            <Row
              label="Guardian"
              value={
                item.guardian_name || item.guardian_mobile
                  ? `${item.guardian_name ?? "—"} · ${item.guardian_mobile ?? "—"}`
                  : "Not added (needed under 18)"
              }
            />
            <Row label="Board" value={item.board_or_university ?? "—"} />
            <Row label="Class 12 marks" value={item.marks_percentage !== null ? `${item.marks_percentage}%` : "—"} />
            <Row label="Created" value={formatDateTime(item.created_at)} />
            <Row label="Recommended" value={formatDateTime(item.recommended_at)} />
            <Row label="Approved" value={formatDateTime(item.approved_at)} />
            <Row label="Accepted" value={formatDateTime(item.accepted_at)} />
            <Row label="Enrolled" value={formatDateTime(item.enrolled_at)} />
          </Card>

          <Card title="Eligibility check">
            <p className="text-xs text-slate-500">
              Rules are approved settings with a source and a date. Age is checked on{" "}
              {formatDate(detail.eligibility.checked_on)}: {detail.eligibility.age_years} years.
            </p>
            {detail.eligibility.rules.length === 0 ? (
              <p className="mt-2 text-slate-600">No eligibility rules for this programme yet.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {detail.eligibility.rules.map((rule) => (
                  <li key={rule.code} className="rounded-lg border border-slate-200 p-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium text-slate-900">{rule.label}</span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-xs ${
                          rule.passed
                            ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                            : "border-red-200 bg-red-50 text-red-800"
                        }`}
                      >
                        {rule.passed ? "Passed" : "Failed"}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-600">{rule.detail}</p>
                    <p className="mt-1 text-xs text-slate-500">
                      Source: {rule.source} · from {formatDate(rule.effective_date)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title={`Checklist and documents (${detail.documents.length})`}>
            <p className="text-xs text-slate-500">
              Four document states: missing, uploaded, verified, returned with a reason. The AI
              suggestion is only a helper. Checked documents stay as they are until a person
              verifies or returns them.
            </p>
            <div className="mt-3 space-y-3">
              {detail.documents.map((doc) => (
                <div key={doc.id} className="rounded-lg border border-slate-200 p-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-medium text-slate-900">{doc.label}</p>
                      <p className="text-xs text-slate-500">
                        {doc.file_name
                          ? `${doc.file_name} · ${Math.max(1, Math.round((doc.size_bytes ?? 0) / 1024))} KB`
                          : "No file yet"}
                      </p>
                    </div>
                    <span className={`rounded-full border px-2 py-0.5 text-xs ${statusTone(doc.status)}`}>
                      {DOC_STATUS_LABEL[doc.status] ?? doc.status}
                    </span>
                  </div>
                  {doc.return_reason && (
                    <p className="mt-1 text-xs text-red-700">Returned: {doc.return_reason}</p>
                  )}
                  {doc.ai_suggestion && (
                    <div className="mt-2 rounded-md border border-slate-200 bg-slate-50 p-2">
                      <p className="text-xs font-semibold text-slate-700">
                        AI suggestion · check it before you verify
                      </p>
                      <dl className="mt-1 grid grid-cols-1 gap-1 text-xs sm:grid-cols-2">
                        {suggestionRows(doc.ai_suggestion).map((row) => (
                          <div key={row.label}>
                            <dt className="text-slate-500">{row.label}</dt>
                            <dd className="text-slate-900">{row.value}</dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  )}
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                    {canWrite && ["draft", "submitted", "recommended", "waiting_list"].includes(status) && (
                      <label className="cursor-pointer rounded-md border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50">
                        {busyKey === `upload-${doc.id}` ? "Uploading..." : doc.has_file ? "Replace file" : "Upload file"}
                        <input
                          type="file"
                          className="hidden"
                          accept="image/jpeg,image/png,image/webp,application/pdf"
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (file) void upload(doc.id, file);
                            e.target.value = "";
                          }}
                        />
                      </label>
                    )}
                    {doc.has_file && can("document.read") && (
                      <a
                        href={`/api/v1/admissions/applications/${id}/documents/${doc.id}/file`}
                        target="_blank"
                        rel="noreferrer"
                        className="rounded-md border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                      >
                        View file
                      </a>
                    )}
                    {can("document.verify") && doc.status === "uploaded" && (
                      <button
                        onClick={() => void docAction(doc, "verify")}
                        disabled={busyKey !== null}
                        className="rounded-md border border-emerald-300 bg-emerald-50 px-2 py-1 text-emerald-800 hover:bg-emerald-100 disabled:opacity-60"
                      >
                        Verify
                      </button>
                    )}
                    {can("document.verify") && (doc.status === "uploaded" || doc.status === "verified") && (
                      <>
                        <input
                          className="input max-w-[200px] py-1 text-xs"
                          placeholder="Reason to return"
                          value={returnReason[doc.id] ?? ""}
                          onChange={(e) => setReturnReason({ ...returnReason, [doc.id]: e.target.value })}
                        />
                        <button
                          onClick={() => void docAction(doc, "return")}
                          disabled={busyKey !== null}
                          className="rounded-md border border-red-300 bg-red-50 px-2 py-1 text-red-800 hover:bg-red-100 disabled:opacity-60"
                        >
                          Return
                        </button>
                      </>
                    )}
                  </div>
                  {can("ai.use") && doc.has_file && (
                    <div className="mt-2 space-y-1">
                      <textarea
                        rows={3}
                        className="input font-mono text-xs"
                        placeholder="Paste the text on the document, then ask the AI helper for a suggestion."
                        value={docText[doc.id] ?? ""}
                        onChange={(e) => setDocText({ ...docText, [doc.id]: e.target.value })}
                      />
                      <button
                        onClick={() => void suggest(doc)}
                        disabled={busyKey !== null}
                        className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                      >
                        {busyKey === `suggest-${doc.id}` ? "Asking..." : "Get AI suggestion"}
                      </button>
                      {docMessage[doc.id] && (
                        <p className="text-xs text-slate-700">{docMessage[doc.id]}</p>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </Card>
        </div>

        <div className="min-w-0 space-y-5">
          <Card title="Next step">
            {can("application.recommend") && status === "submitted" && (
              <button
                onClick={() => void act("/recommend", undefined, "recommend")}
                disabled={busyKey !== null}
                className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
              >
                {busyKey === "recommend" ? "Checking..." : "Recommend (needs every document verified)"}
              </button>
            )}
            {canWaitlist && (
              <button
                onClick={() => void act("/waitlist", undefined, "waitlist")}
                disabled={busyKey !== null}
                className="mt-2 w-full rounded-md border border-amber-400 bg-amber-50 px-4 py-2 text-sm text-amber-900 hover:bg-amber-100 disabled:opacity-60"
              >
                {busyKey === "waitlist" ? "Saving..." : "Put on waiting list"}
              </button>
            )}
            {can("application.approve") && ["recommended", "waiting_list"].includes(status) && (
              <button
                onClick={() => void act("/approve", undefined, "approve")}
                disabled={busyKey !== null}
                className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
              >
                {busyKey === "approve" ? "Approving..." : "Approve: send offer, hold seat and make fee plan"}
              </button>
            )}
            {canWrite && status === "draft" && (
              <button
                onClick={() => void act("/submit", undefined, "submit")}
                disabled={busyKey !== null}
                className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
              >
                {busyKey === "submit" ? "Saving..." : "Submit the application"}
              </button>
            )}
            {canWrite && status === "offered" && (
              <div className="space-y-2">
                <input
                  className="input"
                  placeholder="Payment reference of the first instalment"
                  value={paymentRef}
                  onChange={(e) => setPaymentRef(e.target.value)}
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    onClick={() => void act("/accept", { first_instalment_paid: false }, "accept-only")}
                    disabled={busyKey !== null}
                    className="rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                  >
                    Record acceptance only
                  </button>
                  <button
                    onClick={() =>
                      void act(
                        "/accept",
                        { first_instalment_paid: true, payment_reference: paymentRef },
                        "accept-pay",
                      )
                    }
                    disabled={busyKey !== null}
                    className="rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                  >
                    Accept and pay first instalment
                  </button>
                </div>
              </div>
            )}
            {canWrite && status === "accepted" && (
              <div className="space-y-2">
                <input
                  className="input"
                  placeholder="Payment reference of the first instalment"
                  value={paymentRef}
                  onChange={(e) => setPaymentRef(e.target.value)}
                />
                <button
                  onClick={() => void act("/enrol", { payment_reference: paymentRef }, "enrol")}
                  disabled={busyKey !== null}
                  className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  {busyKey === "enrol" ? "Enrolling..." : "Enrol: first instalment paid"}
                </button>
              </div>
            )}
            {showReject && (
              <div className="mt-3 space-y-2 border-t border-slate-100 pt-3">
                <input
                  className="input"
                  placeholder="Reason to reject"
                  value={rejectReason}
                  onChange={(e) => setRejectReason(e.target.value)}
                />
                <button
                  onClick={() => void act("/reject", { reason: rejectReason }, "reject")}
                  disabled={busyKey !== null}
                  className="rounded-md border border-red-300 bg-red-50 px-3 py-1.5 text-sm text-red-800 hover:bg-red-100 disabled:opacity-60"
                >
                  {busyKey === "reject" ? "Saving..." : "Reject application"}
                </button>
              </div>
            )}
            {!canWrite && !can("application.recommend") && !can("application.approve") && (
              <p className="text-slate-600">Your role can view this application but not change it.</p>
            )}
          </Card>

          <Card title="Seats in this intake">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div>
                <p className="text-xs text-slate-500">Capacity</p>
                <p className="text-lg font-semibold text-slate-900">{detail.seats.capacity}</p>
              </div>
              <div>
                <p className="text-xs text-slate-500">Enrolled</p>
                <p className="text-lg font-semibold text-slate-900">{detail.seats.enrolled}</p>
              </div>
              <div>
                <p className="text-xs text-slate-500">Held</p>
                <p className="text-lg font-semibold text-slate-900">{detail.seats.holds}</p>
              </div>
              <div>
                <p className="text-xs text-slate-500">Free</p>
                <p className="text-lg font-semibold text-slate-900">{detail.seats.free}</p>
              </div>
            </div>
          </Card>

          {detail.offer && (
            <Card title="Offer and seat hold">
              <Row label="Offer status" value={detail.offer.status} />
              <Row label="Offered" value={formatDateTime(detail.offer.offered_at)} />
              <Row label="Reply time ends" value={formatDateTime(detail.offer.expires_at)} />
              {detail.offer.accepted_at && (
                <Row label="Accepted" value={formatDateTime(detail.offer.accepted_at)} />
              )}
              {detail.seat_hold && (
                <>
                  <Row label="Seat hold" value={detail.seat_hold.status} />
                  {detail.seat_hold.release_reason && (
                    <Row label="Hold note" value={detail.seat_hold.release_reason} />
                  )}
                </>
              )}
              <p className="mt-2 text-xs text-slate-500">
                The offer and the seat hold are made in one step under a lock. A worker checks every
                5 minutes and releases holds whose reply time has ended.
              </p>
            </Card>
          )}

          {detail.fee_plan && (
            <Card title="Fee plan">
              <p className="text-lg font-semibold text-slate-900">
                {formatPaise(detail.fee_plan.total_paise)}{" "}
                <span className="text-xs font-normal text-slate-500">({detail.fee_plan.name})</span>
              </p>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full min-w-[420px] text-left text-sm">
                  <thead className="text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-1 pr-3">#</th>
                      <th className="py-1 pr-3">Instalment</th>
                      <th className="py-1 pr-3">Due on</th>
                      <th className="py-1 pr-3">Amount</th>
                      <th className="py-1">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.fee_plan.instalments.map((inst) => (
                      <tr key={inst.id} className="border-t border-slate-100">
                        <td className="py-1.5 pr-3">{inst.sequence}</td>
                        <td className="py-1.5 pr-3">{inst.label}</td>
                        <td className="py-1.5 pr-3">{formatDate(inst.due_on)}</td>
                        <td className="py-1.5 pr-3">{formatPaise(inst.amount_paise)}</td>
                        <td className="py-1.5">
                          <span className={`rounded-full border px-2 py-0.5 text-xs ${statusTone(inst.status)}`}>
                            {inst.status === "paid"
                              ? `Paid${inst.payment_reference ? ` · ${inst.payment_reference}` : ""}`
                              : inst.status.replace("_", " ")}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {detail.student && (
            <Card title="Student record">
              <Row label="Student number" value={detail.student.student_no} />
              <Row label="Name" value={detail.student.full_name} />
              <Row label="Admitted on" value={formatDate(detail.student.admitted_on)} />
              <Row label="Status" value={detail.student.status} />
              <p className="mt-2 text-xs text-slate-500">
                One student record per application. The student_enrolled event is saved in the same
                transaction.
              </p>
            </Card>
          )}
        </div>
      </div>
    </section>
  );
}
