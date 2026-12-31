"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ApplicationItem,
  Board,
  EnquiryItem,
  IntakeOption,
  ProgrammeOption,
  formatDate,
  statusTone,
} from "../../../lib/admissions";
import { api, ApiFailure, Paged } from "../../../lib/api";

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

export default function AdmissionsBoardPage() {
  const router = useRouter();
  const [board, setBoard] = useState<Board | null>(null);
  const [apps, setApps] = useState<ApplicationItem[] | null>(null);
  const [appsCursor, setAppsCursor] = useState<string | null>(null);
  const [enquiries, setEnquiries] = useState<EnquiryItem[] | null>(null);
  const [programmes, setProgrammes] = useState<ProgrammeOption[]>([]);
  const [intakes, setIntakes] = useState<IntakeOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");

  const [showNew, setShowNew] = useState(false);
  const [form, setForm] = useState({
    applicant_name: "",
    mobile: "",
    email: "",
    date_of_birth: "",
    programme_id: "",
    intake_id: "",
    guardian_name: "",
    guardian_mobile: "",
    marks_percentage: "",
  });
  const [formError, setFormError] = useState<string | null>(null);
  const [formFields, setFormFields] = useState<Record<string, string>>({});
  const [duplicate, setDuplicate] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [convertTarget, setConvertTarget] = useState<EnquiryItem | null>(null);
  const [convertForm, setConvertForm] = useState({
    intake_id: "",
    date_of_birth: "",
    marks_percentage: "",
    guardian_name: "",
    guardian_mobile: "",
  });
  const [convertError, setConvertError] = useState<string | null>(null);
  const [convertFields, setConvertFields] = useState<Record<string, string>>({});
  const [convertDuplicate, setConvertDuplicate] = useState<string | null>(null);

  const loadBoard = useCallback(async () => {
    setError(null);
    try {
      setBoard(await api<Board>("/admissions/board"));
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Cannot load the admissions board.");
    }
  }, []);

  const loadApps = useCallback(
    async (cursor?: string) => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ page_size: "25" });
        if (statusFilter) params.set("status", statusFilter);
        if (search) params.set("q", search);
        if (cursor) params.set("cursor", cursor);
        const data = await api<Paged<ApplicationItem>>(`/admissions/applications?${params.toString()}`);
        setApps((prev) => (cursor ? [...(prev ?? []), ...data.items] : data.items));
        setAppsCursor(data.next_cursor);
      } catch (err) {
        setError(err instanceof ApiFailure ? err.message : "Cannot load applications.");
        if (!cursor) setApps([]);
      } finally {
        setLoading(false);
      }
    },
    [statusFilter, search],
  );

  const loadEnquiries = useCallback(async () => {
    try {
      const data = await api<Paged<EnquiryItem>>("/admissions/enquiries?page_size=25&status=open");
      setEnquiries(data.items);
    } catch {
      setEnquiries([]);
    }
  }, []);

  const loadOptions = useCallback(async () => {
    try {
      const [p, i] = await Promise.all([
        api<Paged<ProgrammeOption>>("/masters/programmes?page_size=100&is_active=true"),
        api<Paged<IntakeOption>>("/masters/intakes?page_size=100&is_active=true"),
      ]);
      setProgrammes(p.items);
      setIntakes(i.items);
    } catch {
      // The forms still work after a reload.
    }
  }, []);

  useEffect(() => {
    void loadBoard();
    void loadOptions();
    void loadEnquiries();
  }, [loadBoard, loadOptions, loadEnquiries]);

  useEffect(() => {
    void loadApps();
  }, [loadApps]);

  const filteredIntakes = useMemo(
    () => intakes.filter((i) => !form.programme_id || i.programme_id === form.programme_id),
    [intakes, form.programme_id],
  );
  const convertIntakes = useMemo(
    () => intakes.filter((i) => !convertTarget || i.programme_id === convertTarget.programme_id),
    [intakes, convertTarget],
  );

  async function submitNew(confirm: boolean) {
    setSaving(true);
    setFormError(null);
    setFormFields({});
    try {
      const body: Record<string, unknown> = {
        applicant_name: form.applicant_name,
        mobile: form.mobile,
        email: form.email || undefined,
        date_of_birth: form.date_of_birth,
        programme_id: form.programme_id,
        intake_id: form.intake_id,
        guardian_name: form.guardian_name || undefined,
        guardian_mobile: form.guardian_mobile || undefined,
        marks_percentage: form.marks_percentage === "" ? undefined : Number(form.marks_percentage),
      };
      if (confirm) body.confirm_duplicate = true;
      const data = await api<{ item: ApplicationItem }>("/admissions/applications", { method: "POST", body });
      router.push(`/admissions/application?id=${data.item.id}`);
    } catch (err) {
      if (err instanceof ApiFailure) {
        if (err.code === "DUPLICATE_APPLICANT") {
          setDuplicate(err.message);
          setFormError(null);
        } else {
          setFormError(err.message);
          setFormFields(err.fields);
        }
      } else {
        setFormError("Cannot save the application.");
      }
    } finally {
      setSaving(false);
    }
  }

  async function submitConvert(confirm: boolean) {
    if (!convertTarget) return;
    setSaving(true);
    setConvertError(null);
    setConvertFields({});
    try {
      const body: Record<string, unknown> = {};
      if (convertForm.intake_id) body.intake_id = convertForm.intake_id;
      if (convertForm.date_of_birth) body.date_of_birth = convertForm.date_of_birth;
      if (convertForm.marks_percentage !== "") body.marks_percentage = Number(convertForm.marks_percentage);
      if (convertForm.guardian_name) body.guardian_name = convertForm.guardian_name;
      if (convertForm.guardian_mobile) body.guardian_mobile = convertForm.guardian_mobile;
      if (confirm) body.confirm_duplicate = true;
      const data = await api<{ item: ApplicationItem }>(
        `/admissions/enquiries/${convertTarget.id}/convert`,
        { method: "POST", body },
      );
      router.push(`/admissions/application?id=${data.item.id}`);
    } catch (err) {
      if (err instanceof ApiFailure) {
        if (err.code === "DUPLICATE_APPLICANT") {
          setConvertDuplicate(err.message);
        } else {
          setConvertError(err.message);
          setConvertFields(err.fields);
        }
      } else {
        setConvertError("Cannot convert this enquiry.");
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Admissions Desk</h1>
          <p className="mt-1 text-sm text-slate-600">
            Enquiry → application → document check → recommend → registrar offer and seat hold → fee
            plan → enrolled. One student record.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <Link
            href="/admissions/rules"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Eligibility rules
          </Link>
          <a
            href="/enquiry"
            target="_blank"
            rel="noreferrer"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Public enquiry form
          </a>
          <a
            href="/api/v1/admissions/applications/export.csv"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Export CSV
          </a>
        </div>
      </header>

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}

      {!board && !error && <p className="text-sm text-slate-600">Loading the board...</p>}

      {board && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-xs text-slate-500">Open enquiries</p>
              <p className="text-2xl font-semibold text-slate-900">{board.enquiries_open}</p>
            </div>
            {board.stages.map((stage) => (
              <div key={stage.key} className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-500">{stage.label}</p>
                <p className="text-2xl font-semibold text-slate-900">{stage.count}</p>
              </div>
            ))}
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-semibold text-slate-900">Free seats</h2>
            <p className="text-xs text-slate-500">
              Free = capacity − enrolled − active seat holds. Offers hold a seat for {board.offer_reply_days}{" "}
              days. An expired hold releases the seat by itself.
            </p>
            {board.intakes.length === 0 ? (
              <p className="mt-3 text-sm text-slate-600">
                No active intake yet. Add one in Masters first.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[560px] text-left text-sm">
                  <thead className="text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-1 pr-3">Programme</th>
                      <th className="py-1 pr-3">Intake</th>
                      <th className="py-1 pr-3">Capacity</th>
                      <th className="py-1 pr-3">Enrolled</th>
                      <th className="py-1 pr-3">Held</th>
                      <th className="py-1">Free</th>
                    </tr>
                  </thead>
                  <tbody>
                    {board.intakes.map((item) => (
                      <tr key={item.intake_id} className="border-t border-slate-100">
                        <td className="py-1.5 pr-3 text-slate-900">{item.programme_code}</td>
                        <td className="py-1.5 pr-3 text-slate-700">{item.intake_name}</td>
                        <td className="py-1.5 pr-3">{item.capacity}</td>
                        <td className="py-1.5 pr-3">{item.enrolled}</td>
                        <td className="py-1.5 pr-3">{item.holds}</td>
                        <td className="py-1.5 font-semibold text-slate-900">{item.free}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">Applications</h2>
          <button
            onClick={() => {
              setShowNew((v) => !v);
              setDuplicate(null);
              setFormError(null);
            }}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-800"
          >
            {showNew ? "Close form" : "New application"}
          </button>
        </div>

        {showNew && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submitNew(false);
            }}
            className="mt-4 space-y-3 rounded-lg border border-slate-200 p-4"
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Applicant name" error={formFields.applicant_name}>
                <input
                  className="input mt-1"
                  value={form.applicant_name}
                  onChange={(e) => setForm({ ...form, applicant_name: e.target.value })}
                />
              </Field>
              <Field label="Mobile" error={formFields.mobile}>
                <input
                  className="input mt-1"
                  value={form.mobile}
                  onChange={(e) => setForm({ ...form, mobile: e.target.value })}
                />
              </Field>
              <Field label="Email (optional)" error={formFields.email}>
                <input
                  className="input mt-1"
                  value={form.email}
                  onChange={(e) => setForm({ ...form, email: e.target.value })}
                />
              </Field>
              <Field label="Date of birth" error={formFields.date_of_birth}>
                <input
                  type="date"
                  className="input mt-1"
                  value={form.date_of_birth}
                  onChange={(e) => setForm({ ...form, date_of_birth: e.target.value })}
                />
              </Field>
              <Field label="Programme" error={formFields.programme_id}>
                <select
                  className="input mt-1"
                  value={form.programme_id}
                  onChange={(e) => setForm({ ...form, programme_id: e.target.value, intake_id: "" })}
                >
                  <option value="">Choose a programme</option>
                  {programmes.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.code} · {p.name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Intake" error={formFields.intake_id}>
                <select
                  className="input mt-1"
                  value={form.intake_id}
                  onChange={(e) => setForm({ ...form, intake_id: e.target.value })}
                >
                  <option value="">Choose an intake</option>
                  {filteredIntakes.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name} ({i.academic_year})
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Guardian name"
                error={formFields.guardian_name}
                hint="Needed when the applicant is under 18."
              >
                <input
                  className="input mt-1"
                  value={form.guardian_name}
                  onChange={(e) => setForm({ ...form, guardian_name: e.target.value })}
                />
              </Field>
              <Field label="Guardian mobile" error={formFields.guardian_mobile}>
                <input
                  className="input mt-1"
                  value={form.guardian_mobile}
                  onChange={(e) => setForm({ ...form, guardian_mobile: e.target.value })}
                />
              </Field>
              <Field label="Class 12 marks % (optional)" error={formFields.marks_percentage}>
                <input
                  className="input mt-1"
                  value={form.marks_percentage}
                  onChange={(e) => setForm({ ...form, marks_percentage: e.target.value })}
                />
              </Field>
            </div>
            {formError && (
              <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
                {formError}
              </p>
            )}
            {duplicate && (
              <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                <p>{duplicate}</p>
                <button
                  type="button"
                  onClick={() => void submitNew(true)}
                  disabled={saving}
                  className="mt-2 rounded-md border border-amber-400 bg-white px-3 py-1 text-sm text-amber-900 hover:bg-amber-100"
                >
                  Create anyway
                </button>
              </div>
            )}
            <button
              type="submit"
              disabled={saving}
              className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {saving ? "Saving..." : "Create application"}
            </button>
          </form>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            setSearch(searchInput);
          }}
          className="mt-4 flex flex-wrap items-end gap-3"
        >
          <Field label="Status">
            <select
              className="input mt-1"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">All</option>
              <option value="draft">Draft</option>
              <option value="submitted">Submitted</option>
              <option value="recommended">Recommended</option>
              <option value="waiting_list">Waiting list</option>
              <option value="offered">Offer sent</option>
              <option value="accepted">Accepted</option>
              <option value="enrolled">Enrolled</option>
              <option value="offer_expired">Offer expired</option>
              <option value="rejected">Rejected</option>
              <option value="merged">Merged</option>
            </select>
          </Field>
          <Field label="Search name, number or mobile">
            <input
              className="input mt-1"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Riya Verma or APP-2026-0001"
            />
          </Field>
          <button
            type="submit"
            className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Apply
          </button>
        </form>

        {!apps && !error && <p className="mt-3 text-sm text-slate-600">Loading applications...</p>}
        {apps && apps.length === 0 && (
          <p className="mt-3 text-sm text-slate-600">
            No applications yet. Create one with the button above, or convert an enquiry.
          </p>
        )}
        {apps && apps.length > 0 && (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr>
                  <th className="py-1 pr-3">Number</th>
                  <th className="py-1 pr-3">Applicant</th>
                  <th className="py-1 pr-3">Programme / intake</th>
                  <th className="py-1 pr-3">Marks</th>
                  <th className="py-1 pr-3">Status</th>
                  <th className="py-1">Created</th>
                </tr>
              </thead>
              <tbody>
                {apps.map((app) => (
                  <tr key={app.id} className="border-t border-slate-100">
                    <td className="py-1.5 pr-3">
                      <Link className="font-medium text-slate-900 underline" href={`/admissions/application?id=${app.id}`}>
                        {app.application_no}
                      </Link>
                    </td>
                    <td className="py-1.5 pr-3 text-slate-700">{app.applicant_name}</td>
                    <td className="py-1.5 pr-3 text-slate-600">
                      {app.programme_code} · {app.intake_name}
                    </td>
                    <td className="py-1.5 pr-3">{app.marks_percentage ?? "—"}</td>
                    <td className="py-1.5 pr-3">
                      <span className={`inline-block rounded-full border px-2 py-0.5 text-xs ${statusTone(app.status)}`}>
                        {app.status_label}
                      </span>
                    </td>
                    <td className="py-1.5 text-slate-600">{formatDate(app.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {appsCursor && (
              <button
                onClick={() => void loadApps(appsCursor)}
                disabled={loading}
                className="mt-3 rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
              >
                {loading ? "Loading..." : "Load more"}
              </button>
            )}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="text-base font-semibold text-slate-900">Open enquiries</h2>
        {!enquiries && <p className="mt-2 text-sm text-slate-600">Loading enquiries...</p>}
        {enquiries && enquiries.length === 0 && (
          <p className="mt-2 text-sm text-slate-600">
            No open enquiries. The public form at /enquiry adds them here.
          </p>
        )}
        {enquiries && enquiries.length > 0 && (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[620px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr>
                  <th className="py-1 pr-3">Number</th>
                  <th className="py-1 pr-3">Name</th>
                  <th className="py-1 pr-3">Mobile</th>
                  <th className="py-1 pr-3">Programme</th>
                  <th className="py-1">Action</th>
                </tr>
              </thead>
              <tbody>
                {enquiries.map((enq) => (
                  <tr key={enq.id} className="border-t border-slate-100">
                    <td className="py-1.5 pr-3 font-medium text-slate-900">{enq.enquiry_no}</td>
                    <td className="py-1.5 pr-3 text-slate-700">{enq.full_name}</td>
                    <td className="py-1.5 pr-3 text-slate-600">{enq.mobile}</td>
                    <td className="py-1.5 pr-3 text-slate-600">{enq.programme_name}</td>
                    <td className="py-1.5">
                      <button
                        onClick={() => {
                          setConvertTarget(enq);
                          setConvertError(null);
                          setConvertFields({});
                          setConvertDuplicate(null);
                          setConvertForm({
                            intake_id: enq.intake_id ?? "",
                            date_of_birth: enq.date_of_birth ?? "",
                            marks_percentage: "",
                            guardian_name: "",
                            guardian_mobile: "",
                          });
                        }}
                        className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                      >
                        Convert to application
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {convertTarget && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submitConvert(false);
            }}
            className="mt-4 space-y-3 rounded-lg border border-slate-300 bg-slate-50 p-4"
          >
            <div className="flex items-center justify-between">
              <p className="text-sm font-semibold text-slate-900">
                Convert {convertTarget.enquiry_no} · {convertTarget.full_name}
              </p>
              <button
                type="button"
                onClick={() => setConvertTarget(null)}
                className="text-xs text-slate-600 underline"
              >
                Cancel
              </button>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Intake" error={convertFields.intake_id}>
                <select
                  className="input mt-1"
                  value={convertForm.intake_id}
                  onChange={(e) => setConvertForm({ ...convertForm, intake_id: e.target.value })}
                >
                  <option value="">Choose an intake</option>
                  {convertIntakes.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name} ({i.academic_year})
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Date of birth" error={convertFields.date_of_birth}>
                <input
                  type="date"
                  className="input mt-1"
                  value={convertForm.date_of_birth}
                  onChange={(e) => setConvertForm({ ...convertForm, date_of_birth: e.target.value })}
                />
              </Field>
              <Field label="Class 12 marks %" error={convertFields.marks_percentage}>
                <input
                  className="input mt-1"
                  value={convertForm.marks_percentage}
                  onChange={(e) => setConvertForm({ ...convertForm, marks_percentage: e.target.value })}
                />
              </Field>
              <Field label="Guardian name" error={convertFields.guardian_name}>
                <input
                  className="input mt-1"
                  value={convertForm.guardian_name}
                  onChange={(e) => setConvertForm({ ...convertForm, guardian_name: e.target.value })}
                />
              </Field>
              <Field label="Guardian mobile" error={convertFields.guardian_mobile}>
                <input
                  className="input mt-1"
                  value={convertForm.guardian_mobile}
                  onChange={(e) => setConvertForm({ ...convertForm, guardian_mobile: e.target.value })}
                />
              </Field>
            </div>
            {convertError && (
              <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
                {convertError}
              </p>
            )}
            {convertDuplicate && (
              <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                <p>{convertDuplicate}</p>
                <button
                  type="button"
                  onClick={() => void submitConvert(true)}
                  disabled={saving}
                  className="mt-2 rounded-md border border-amber-400 bg-white px-3 py-1 text-sm text-amber-900 hover:bg-amber-100"
                >
                  Convert anyway
                </button>
              </div>
            )}
            <button
              type="submit"
              disabled={saving}
              className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {saving ? "Saving..." : "Create application and checklist"}
            </button>
          </form>
        )}
      </div>
    </section>
  );
}
