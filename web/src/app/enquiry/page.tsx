"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { PublicProgramme, formatDate } from "../../lib/admissions";
import { api, ApiFailure } from "../../lib/api";
import { formatPaise } from "../../lib/roles";

type ProgrammesResponse = {
  organization: { name: string };
  programmes: PublicProgramme[];
  currency: string;
};

type EnquirySuccess = { enquiry_no: string; message: string; programme: string };

const ORG_SLUG = process.env.NEXT_PUBLIC_ORG_SLUG ?? "mit-indore";

export default function EnquiryPage() {
  const [data, setData] = useState<ProgrammesResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [form, setForm] = useState({
    programme_id: "",
    intake_id: "",
    full_name: "",
    mobile: "",
    email: "",
    date_of_birth: "",
    notes: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [success, setSuccess] = useState<EnquirySuccess | null>(null);

  useEffect(() => {
    api<ProgrammesResponse>(`/public/${ORG_SLUG}/programmes`)
      .then(setData)
      .catch((err) =>
        setLoadError(err instanceof ApiFailure ? err.message : "Cannot load the enquiry form."),
      );
  }, []);

  const programme = useMemo(
    () => data?.programmes.find((p) => p.programme_id === form.programme_id),
    [data, form.programme_id],
  );
  const intake = useMemo(
    () => programme?.intakes.find((i) => i.intake_id === form.intake_id),
    [programme, form.intake_id],
  );

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    setFields({});
    try {
      const body = {
        programme_id: form.programme_id,
        intake_id: form.intake_id || undefined,
        full_name: form.full_name,
        mobile: form.mobile,
        email: form.email || undefined,
        date_of_birth: form.date_of_birth || undefined,
        notes: form.notes || undefined,
      };
      const result = await api<EnquirySuccess>(`/public/${ORG_SLUG}/enquiries`, {
        method: "POST",
        body,
      });
      setSuccess(result);
    } catch (err) {
      if (err instanceof ApiFailure) {
        setError(err.message);
        setFields(err.fields);
      } else {
        setError("Cannot send the enquiry. Try again.");
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="mx-auto w-full max-w-xl px-4 py-8 sm:px-6">
      <header>
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
          {data?.organization.name ?? "Admissions enquiry"}
        </p>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">Admission enquiry</h1>
        <p className="mt-1 text-sm text-slate-600">
          Fill this short form. The admissions office will call you. No account is needed.
        </p>
      </header>

      {loadError && (
        <p role="alert" className="mt-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {loadError}
        </p>
      )}

      {!data && !loadError && <p className="mt-4 text-sm text-slate-600">Loading programmes...</p>}

      {success && (
        <div className="mt-6 rounded-xl border border-emerald-200 bg-emerald-50 p-5 text-emerald-900">
          <h2 className="text-lg font-semibold">Enquiry saved</h2>
          <p className="mt-1 text-sm">
            Your enquiry number is <strong>{success.enquiry_no}</strong> for {success.programme}.
          </p>
          <p className="mt-1 text-sm">{success.message}</p>
          <button
            onClick={() => {
              setSuccess(null);
              setForm({
                programme_id: "",
                intake_id: "",
                full_name: "",
                mobile: "",
                email: "",
                date_of_birth: "",
                notes: "",
              });
            }}
            className="mt-3 rounded-md border border-emerald-400 bg-white px-3 py-1.5 text-sm text-emerald-900 hover:bg-emerald-100"
          >
            Send another enquiry
          </button>
        </div>
      )}

      {data && !success && (
        <form
          onSubmit={submit}
          className="mt-6 space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <label className="block text-sm">
            <span className="font-medium text-slate-700">Programme</span>
            <select
              required
              className="input mt-1"
              value={form.programme_id}
              onChange={(e) => setForm({ ...form, programme_id: e.target.value, intake_id: "" })}
            >
              <option value="">Choose a programme</option>
              {data.programmes.map((p) => (
                <option key={p.programme_id} value={p.programme_id}>
                  {p.code} · {p.name}
                </option>
              ))}
            </select>
            {fields.programme_id && <span className="text-xs text-red-700">{fields.programme_id}</span>}
          </label>

          <label className="block text-sm">
            <span className="font-medium text-slate-700">Intake (optional)</span>
            <select
              className="input mt-1"
              value={form.intake_id}
              onChange={(e) => setForm({ ...form, intake_id: e.target.value })}
            >
              <option value="">Not sure yet</option>
              {(programme?.intakes ?? []).map((i) => (
                <option key={i.intake_id} value={i.intake_id}>
                  {i.name} · {i.seats.free} seats free
                </option>
              ))}
            </select>
            {fields.intake_id && <span className="text-xs text-red-700">{fields.intake_id}</span>}
          </label>

          {intake && (
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
              <p>
                Starts {formatDate(intake.starts_on)} · {intake.seats.free} of {intake.seats.capacity}{" "}
                seats free
              </p>
              {intake.fee && (
                <>
                  <p className="mt-1 font-medium text-slate-900">
                    Total fee {formatPaise(intake.fee.total_paise)} ({intake.fee.name})
                  </p>
                  <ul className="mt-1 list-disc pl-5">
                    {intake.fee.instalments.map((inst, index) => (
                      <li key={index}>
                        {inst.label}: {formatPaise(inst.amount_paise)}
                        {inst.due_after_days > 0
                          ? ` (after ${inst.due_after_days} days)`
                          : " (at admission)"}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}

          <label className="block text-sm">
            <span className="font-medium text-slate-700">Full name</span>
            <input
              required
              className="input mt-1"
              value={form.full_name}
              onChange={(e) => setForm({ ...form, full_name: e.target.value })}
            />
            {fields.full_name && <span className="text-xs text-red-700">{fields.full_name}</span>}
          </label>

          <label className="block text-sm">
            <span className="font-medium text-slate-700">Mobile number</span>
            <input
              required
              className="input mt-1"
              inputMode="tel"
              placeholder="9826012345"
              value={form.mobile}
              onChange={(e) => setForm({ ...form, mobile: e.target.value })}
            />
            {fields.mobile && <span className="text-xs text-red-700">{fields.mobile}</span>}
          </label>

          <label className="block text-sm">
            <span className="font-medium text-slate-700">Email (optional)</span>
            <input
              type="email"
              className="input mt-1"
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
            />
            {fields.email && <span className="text-xs text-red-700">{fields.email}</span>}
          </label>

          <label className="block text-sm">
            <span className="font-medium text-slate-700">Date of birth (optional)</span>
            <input
              type="date"
              className="input mt-1"
              value={form.date_of_birth}
              onChange={(e) => setForm({ ...form, date_of_birth: e.target.value })}
            />
            {fields.date_of_birth && <span className="text-xs text-red-700">{fields.date_of_birth}</span>}
          </label>

          <label className="block text-sm">
            <span className="font-medium text-slate-700">Questions (optional)</span>
            <textarea
              rows={3}
              className="input mt-1"
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
            />
            {fields.notes && <span className="text-xs text-red-700">{fields.notes}</span>}
          </label>

          {error && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={saving}
            className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            {saving ? "Sending..." : "Send enquiry"}
          </button>
        </form>
      )}

      <p className="mt-6 text-center text-xs text-slate-500">
        <Link className="underline" href="/login">
          Staff sign in
        </Link>
      </p>
    </main>
  );
}
