"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ProgrammeOption,
  RULE_TYPE_LABEL,
  RuleItem,
  formatDate,
  ruleValueText,
} from "../../../../lib/admissions";
import { api, ApiFailure, Session } from "../../../../lib/api";

type RulesResponse = {
  items: RuleItem[];
  programmes: ProgrammeOption[];
  document_kinds: { value: string; label: string }[];
};

const RULE_TYPES = ["min_age_years", "min_percentage", "required_documents", "guardian_under_age"];

const EMPTY_FORM = {
  id: "",
  version: 0,
  programme_id: "",
  code: "",
  label: "",
  rule_type: "min_percentage",
  valueText: "",
  source: "",
  effective_date: "",
  is_active: true,
};

export default function RulesPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [data, setData] = useState<RulesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [formFields, setFormFields] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const params = filter ? `?programme_id=${encodeURIComponent(filter)}` : "";
      setData(await api<RulesResponse>(`/admissions/rules${params}`));
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Cannot load the eligibility rules.");
    }
  }, [filter]);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => setSession(null));
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const canEdit = Boolean(session?.permissions.includes("admissions.rules"));
  const programmes = data?.programmes ?? [];
  const programmeName = useMemo(() => {
    const map: Record<string, string> = {};
    for (const p of programmes) map[p.id] = `${p.code} · ${p.name}`;
    return map;
  }, [programmes]);

  function startEdit(rule: RuleItem) {
    setFormFields({});
    setFormError(null);
    setForm({
      id: rule.id,
      version: rule.version,
      programme_id: rule.programme_id,
      code: rule.code,
      label: rule.label,
      rule_type: rule.rule_type,
      valueText: ruleValueText(rule).replace(/^Under /, ""),
      source: rule.source,
      effective_date: rule.effective_date,
      is_active: rule.is_active,
    });
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setFormError(null);
    setFormFields({});
    try {
      let value: unknown;
      if (form.rule_type === "required_documents") {
        value = {
          kinds: form.valueText
            .split(",")
            .map((k) => k.trim())
            .filter(Boolean),
        };
      } else {
        value = form.valueText === "" ? undefined : Number(form.valueText);
      }
      if (form.id) {
        const body = {
          label: form.label,
          value,
          source: form.source,
          effective_date: form.effective_date,
          is_active: form.is_active,
        };
        await api<{ item: RuleItem }>(`/admissions/rules/${form.id}`, {
          method: "PATCH",
          body,
          version: form.version,
        });
      } else {
        const body = {
          programme_id: form.programme_id,
          code: form.code,
          label: form.label,
          rule_type: form.rule_type,
          value,
          source: form.source,
          effective_date: form.effective_date,
          is_active: form.is_active,
        };
        await api<{ item: RuleItem }>("/admissions/rules", { method: "POST", body });
      }
      setForm(EMPTY_FORM);
      await load();
    } catch (err) {
      if (err instanceof ApiFailure) {
        setFormError(err.message);
        setFormFields(err.fields);
      } else {
        setFormError("Cannot save the rule.");
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="space-y-5">
      <header>
        <Link className="text-xs text-slate-600 underline" href="/admissions">
          Back to the board
        </Link>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">Eligibility rules</h1>
        <p className="mt-1 text-sm text-slate-600">
          Each rule is an approved setting with a source and an effective date. The Registrar
          approves changes. The admissions check runs these rules and keeps the source and date.
        </p>
      </header>

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}

      <label className="block max-w-sm text-sm">
        <span className="font-medium text-slate-700">Filter by programme</span>
        <select className="input mt-1" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">All programmes</option>
          {programmes.map((p) => (
            <option key={p.id} value={p.id}>
              {p.code} · {p.name}
            </option>
          ))}
        </select>
      </label>

      {!data && !error && <p className="text-sm text-slate-600">Loading rules...</p>}

      {data && data.items.length === 0 && (
        <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">
          No eligibility rules yet. The Registrar can add the first rule below.
        </p>
      )}

      {data && data.items.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white p-4">
          <table className="w-full min-w-[820px] text-left text-sm">
            <thead className="text-xs uppercase text-slate-500">
              <tr>
                <th className="py-1 pr-3">Programme</th>
                <th className="py-1 pr-3">Rule</th>
                <th className="py-1 pr-3">Value</th>
                <th className="py-1 pr-3">Source</th>
                <th className="py-1 pr-3">From</th>
                <th className="py-1 pr-3">Version</th>
                <th className="py-1" />
              </tr>
            </thead>
            <tbody>
              {data.items.map((rule) => (
                <tr key={rule.id} className="border-t border-slate-100">
                  <td className="py-1.5 pr-3 text-slate-600">{programmeName[rule.programme_id] ?? rule.programme_id}</td>
                  <td className="py-1.5 pr-3">
                    <span className="font-medium text-slate-900">{rule.label}</span>
                    <span className="block text-xs text-slate-500">
                      {rule.code} · {RULE_TYPE_LABEL[rule.rule_type] ?? rule.rule_type}
                      {rule.is_active ? "" : " · inactive"}
                    </span>
                  </td>
                  <td className="py-1.5 pr-3">{ruleValueText(rule)}</td>
                  <td className="py-1.5 pr-3 text-slate-600">{rule.source}</td>
                  <td className="py-1.5 pr-3 text-slate-600">{formatDate(rule.effective_date)}</td>
                  <td className="py-1.5 pr-3">{rule.version}</td>
                  <td className="py-1.5">
                    {canEdit && (
                      <button
                        onClick={() => startEdit(rule)}
                        className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                      >
                        Edit
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {canEdit && data && (
        <form
          onSubmit={submit}
          className="space-y-3 rounded-xl border border-slate-200 bg-white p-4"
        >
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900">
              {form.id ? "Change a rule" : "Add a rule"}
            </h2>
            {form.id && (
              <button
                type="button"
                onClick={() => {
                  setForm(EMPTY_FORM);
                  setFormFields({});
                  setFormError(null);
                }}
                className="text-xs text-slate-600 underline"
              >
                Cancel edit
              </button>
            )}
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Programme</span>
              <select
                className="input mt-1"
                value={form.programme_id}
                disabled={Boolean(form.id)}
                onChange={(e) => setForm({ ...form, programme_id: e.target.value })}
              >
                <option value="">Choose a programme</option>
                {programmes.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.code} · {p.name}
                  </option>
                ))}
              </select>
              {formFields.programme_id && <span className="text-xs text-red-700">{formFields.programme_id}</span>}
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Code</span>
              <input
                className="input mt-1"
                value={form.code}
                disabled={Boolean(form.id)}
                placeholder="min_marks_2027"
                onChange={(e) => setForm({ ...form, code: e.target.value })}
              />
              {formFields.code && <span className="text-xs text-red-700">{formFields.code}</span>}
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Rule type</span>
              <select
                className="input mt-1"
                value={form.rule_type}
                disabled={Boolean(form.id)}
                onChange={(e) => setForm({ ...form, rule_type: e.target.value })}
              >
                {RULE_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {RULE_TYPE_LABEL[type] ?? type}
                  </option>
                ))}
              </select>
              {formFields.rule_type && <span className="text-xs text-red-700">{formFields.rule_type}</span>}
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Label</span>
              <input
                className="input mt-1"
                value={form.label}
                placeholder="Minimum class 12 marks"
                onChange={(e) => setForm({ ...form, label: e.target.value })}
              />
              {formFields.label && <span className="text-xs text-red-700">{formFields.label}</span>}
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Value</span>
              <input
                className="input mt-1"
                value={form.valueText}
                placeholder={
                  form.rule_type === "required_documents"
                    ? "photo, marksheet_10, marksheet_12, id_proof"
                    : form.rule_type === "min_percentage"
                      ? "45"
                      : "18"
                }
                onChange={(e) => setForm({ ...form, valueText: e.target.value })}
              />
              {form.rule_type === "required_documents" && (
                <span className="text-xs text-slate-500">
                  Use the document kinds from: {data.document_kinds.map((k) => k.value).join(", ")}
                </span>
              )}
              {formFields.value && <span className="text-xs text-red-700">{formFields.value}</span>}
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Source</span>
              <input
                className="input mt-1"
                value={form.source}
                placeholder="Academic Council minutes, 12 June 2026"
                onChange={(e) => setForm({ ...form, source: e.target.value })}
              />
              {formFields.source && <span className="text-xs text-red-700">{formFields.source}</span>}
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-700">Effective date</span>
              <input
                type="date"
                className="input mt-1"
                value={form.effective_date}
                onChange={(e) => setForm({ ...form, effective_date: e.target.value })}
              />
              {formFields.effective_date && <span className="text-xs text-red-700">{formFields.effective_date}</span>}
            </label>
            <label className="flex items-center gap-2 self-end text-sm text-slate-700">
              <input
                type="checkbox"
                checked={form.is_active}
                onChange={(e) => setForm({ ...form, is_active: e.target.checked })}
              />
              Active
            </label>
          </div>
          {formError && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {formError}
            </p>
          )}
          <button
            type="submit"
            disabled={saving}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            {saving ? "Saving..." : form.id ? "Save changes" : "Add rule"}
          </button>
        </form>
      )}
    </section>
  );
}
