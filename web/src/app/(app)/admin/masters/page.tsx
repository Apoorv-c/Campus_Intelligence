"use client";

import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure, Paged } from "../../../../lib/api";
import { KINDS } from "../../../../lib/masters";
import type { ColumnDef, FieldDef, KindDef } from "../../../../lib/masters";
import { formatPaise } from "../../../../lib/roles";

type MItem = Record<string, unknown> & { id: string; version: number };
type RefItem = { id: string; code?: string; name: string; programme_id?: string; academic_year?: string };
type Refs = { programmes: RefItem[]; intakes: RefItem[] };
type Instalment = { sequence?: number; label: string; amount_paise: number; due_after_days: number };
type InstRow = { label: string; amount_rupees: string; due_after_days: string };

function refLabel(kind: "programmes" | "intakes", id: string, refs: Refs): string {
  const list = refs[kind];
  const found = list.find((r) => r.id === id);
  if (!found) return "—";
  if (kind === "programmes") return `${found.code ?? ""} — ${found.name}`;
  return `${found.name}${found.academic_year ? ` (${found.academic_year})` : ""}`;
}

function initValues(def: KindDef, item: MItem | null): Record<string, string | boolean> {
  const out: Record<string, string | boolean> = {};
  for (const field of def.fields) {
    if (field.type === "instalments") continue;
    const current = item ? item[field.key] : null;
    if (field.type === "checkbox") {
      out[field.key] = typeof current === "boolean" ? current : field.defaultValue === true;
    } else if (current !== null && current !== undefined) {
      out[field.key] = String(current);
    } else if (typeof field.defaultValue === "string") {
      out[field.key] = field.defaultValue;
    } else {
      out[field.key] = "";
    }
  }
  return out;
}

function initInstalments(item: MItem | null): InstRow[] {
  const raw = item && Array.isArray(item.instalments) ? (item.instalments as Instalment[]) : [];
  if (raw.length === 0) {
    return [{ label: "First instalment", amount_rupees: "", due_after_days: "0" }];
  }
  return raw.map((i) => ({
    label: i.label,
    amount_rupees: String(i.amount_paise / 100),
    due_after_days: String(i.due_after_days),
  }));
}

function cellText(col: ColumnDef, item: MItem, refs: Refs): string {
  const value = item[col.key];
  if (col.type === "bool") return value ? "Yes" : "No";
  if (col.type === "ref") {
    return value && col.refKind ? refLabel(col.refKind, String(value), refs) : "—";
  }
  if (col.type === "rupees") return formatPaise(value as number);
  if (col.type === "instalments") {
    const list = Array.isArray(value) ? (value as Instalment[]) : [];
    return list.map((i) => formatPaise(i.amount_paise)).join(" + ") || "—";
  }
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

export default function MastersPage() {
  const [activeKey, setActiveKey] = useState(KINDS[0].key);
  const activeDef = KINDS.find((k) => k.key === activeKey) ?? KINDS[0];

  const [refs, setRefs] = useState<Refs>({ programmes: [], intakes: [] });
  const [items, setItems] = useState<MItem[] | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<MItem | null>(null);
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [instRows, setInstRows] = useState<InstRow[]>([]);
  const [formError, setFormError] = useState<ApiFailure | null>(null);
  const [saving, setSaving] = useState(false);

  const [importOpen, setImportOpen] = useState(false);
  const [csvText, setCsvText] = useState("");
  const [importError, setImportError] = useState<ApiFailure | null>(null);
  const [importMessage, setImportMessage] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  const loadRefs = useCallback(async () => {
    try {
      const [programmes, intakes] = await Promise.all([
        api<Paged<RefItem>>("/masters/programmes?page_size=100"),
        api<Paged<RefItem>>("/masters/intakes?page_size=100"),
      ]);
      setRefs({ programmes: programmes.items, intakes: intakes.items });
    } catch {
      // The list panel shows the real error.
    }
  }, []);

  const load = useCallback(
    async (kind: string, q: string, cursor?: string) => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ page_size: "25" });
        if (q.trim()) params.set("q", q.trim());
        if (cursor) params.set("cursor", cursor);
        const data = await api<Paged<MItem>>(`/masters/${kind}?${params.toString()}`);
        setItems((prev) => (cursor ? [...(prev ?? []), ...data.items] : data.items));
        setNextCursor(data.next_cursor);
      } catch (err) {
        setError(err instanceof ApiFailure ? err.message : "Cannot load the list.");
        if (!cursor) setItems([]);
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    void loadRefs();
  }, [loadRefs]);

  useEffect(() => {
    void load(activeKey, query);
  }, [activeKey, query, load]);

  function switchKind(key: string) {
    setActiveKey(key);
    setItems(null);
    setNextCursor(null);
    setFormOpen(false);
    setEditing(null);
    setFormError(null);
    setImportOpen(false);
    setImportError(null);
    setImportMessage(null);
    setImportMessage(null);
    setSearch("");
    setQuery("");
  }

  function openAdd() {
    setEditing(null);
    setValues(initValues(activeDef, null));
    setInstRows(initInstalments(null));
    setFormError(null);
    setFormOpen(true);
    setImportOpen(false);
  }

  function openEdit(item: MItem) {
    setEditing(item);
    setValues(initValues(activeDef, item));
    setInstRows(initInstalments(item));
    setFormError(null);
    setFormOpen(true);
    setImportOpen(false);
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setFormError(null);
    const payload: Record<string, unknown> = {};
    for (const field of activeDef.fields) {
      if (field.type === "instalments") continue;
      const raw = values[field.key];
      if (field.type === "checkbox") {
        payload[field.key] = Boolean(raw);
        continue;
      }
      const text = String(raw ?? "").trim();
      if (text === "") {
        if (field.required) {
          payload[field.key] = field.type === "number" ? null : "";
        } else if (editing && (field.type === "ref" || field.type === "date")) {
          payload[field.key] = null;
        }
        continue;
      }
      payload[field.key] = field.type === "number" ? Number(text) : text;
    }
    if (activeDef.fields.some((f) => f.type === "instalments")) {
      payload.instalments = instRows.map((r) => ({
        label: r.label,
        amount_paise: Math.round(Number(r.amount_rupees || 0) * 100),
        due_after_days: Math.round(Number(r.due_after_days || 0)),
      }));
    }
    try {
      if (editing) {
        await api(`/masters/${activeDef.key}/${editing.id}`, {
          method: "PATCH",
          body: payload,
          version: editing.version,
        });
      } else {
        await api(`/masters/${activeDef.key}`, { method: "POST", body: payload });
      }
      setFormOpen(false);
      setEditing(null);
      await load(activeDef.key, query);
      if (activeDef.key === "programmes" || activeDef.key === "intakes") await loadRefs();
    } catch (err) {
      setFormError(
        err instanceof ApiFailure
          ? err
          : new ApiFailure(0, { code: "ERROR", message: "Could not save this record." }),
      );
    } finally {
      setSaving(false);
    }
  }

  async function runImport(event: React.FormEvent) {
    event.preventDefault();
    setImporting(true);
    setImportError(null);
    setImportMessage(null);
    try {
      const res = await api<{ imported: number }>(`/masters/${activeDef.key}/import`, {
        method: "POST",
        raw: csvText,
      });
      setImportMessage(`Imported ${res.imported} row(s).`);
      setCsvText("");
      await load(activeDef.key, query);
      if (activeDef.key === "programmes" || activeDef.key === "intakes") await loadRefs();
    } catch (err) {
      setImportError(
        err instanceof ApiFailure
          ? err
          : new ApiFailure(0, { code: "ERROR", message: "The import failed." }),
      );
    } finally {
      setImporting(false);
    }
  }

  function refOptions(field: FieldDef): RefItem[] {
    if (field.refKind === "intakes" && typeof values.programme_id === "string" && values.programme_id) {
      return refs.intakes.filter((i) => i.programme_id === values.programme_id);
    }
    return field.refKind ? refs[field.refKind] : [];
  }

  return (
    <section className="space-y-5">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">Masters</h1>
        <p className="mt-1 text-sm text-slate-600">
          Programmes, intakes, sections, rooms, teachers, courses and fee structures. Add one by form
          or many from a CSV file.
        </p>
      </header>

      <div className="flex flex-wrap gap-1 rounded-xl border border-slate-200 bg-white p-2">
        {KINDS.map((kind) => (
          <button
            key={kind.key}
            onClick={() => switchKind(kind.key)}
            className={`rounded-md px-3 py-1.5 text-sm ${
              kind.key === activeKey ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            {kind.title}
          </button>
        ))}
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap gap-2">
          <button
            onClick={openAdd}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            Add {activeDef.singular}
          </button>
          <button
            onClick={() => {
              setImportOpen((open) => !open);
              setFormOpen(false);
              setImportError(null);
            }}
            className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            {importOpen ? "Close import" : "Import CSV"}
          </button>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setQuery(search);
          }}
          className="flex items-end gap-2"
        >
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={`Search ${activeDef.title.toLowerCase()}`}
            className="input min-w-[12rem]"
          />
          <button
            type="submit"
            className="rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Search
          </button>
        </form>
      </div>

      {formOpen && (
        <form onSubmit={save} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">
            {editing ? `Edit ${activeDef.singular}` : `Add ${activeDef.singular}`}
          </h2>
          <div className="mt-3 grid gap-4 sm:grid-cols-2">
            {activeDef.fields.map((field) => {
              if (field.type === "instalments") {
                return (
                  <div key={field.key} className="sm:col-span-2">
                    <span className="text-sm font-medium text-slate-700">Instalments (amounts in rupees)</span>
                    <div className="mt-2 space-y-2">
                      {instRows.map((row, index) => (
                        <div key={index} className="grid gap-2 sm:grid-cols-[1fr_9rem_8rem_auto] sm:items-end">
                          <label className="text-xs text-slate-600">
                            Label
                            <input
                              value={row.label}
                              onChange={(e) => {
                                const next = [...instRows];
                                next[index] = { ...row, label: e.target.value };
                                setInstRows(next);
                              }}
                              className="input mt-1"
                            />
                          </label>
                          <label className="text-xs text-slate-600">
                            Amount (₹)
                            <input
                              inputMode="decimal"
                              value={row.amount_rupees}
                              onChange={(e) => {
                                const next = [...instRows];
                                next[index] = { ...row, amount_rupees: e.target.value };
                                setInstRows(next);
                              }}
                              className="input mt-1"
                            />
                          </label>
                          <label className="text-xs text-slate-600">
                            Due after (days)
                            <input
                              inputMode="numeric"
                              value={row.due_after_days}
                              onChange={(e) => {
                                const next = [...instRows];
                                next[index] = { ...row, due_after_days: e.target.value };
                                setInstRows(next);
                              }}
                              className="input mt-1"
                            />
                          </label>
                          <button
                            type="button"
                            onClick={() => setInstRows(instRows.filter((_, i) => i !== index))}
                            disabled={instRows.length === 1}
                            className="rounded-md border border-slate-300 px-3 py-2 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                          >
                            Remove
                          </button>
                        </div>
                      ))}
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        setInstRows([...instRows, { label: "", amount_rupees: "", due_after_days: "90" }])
                      }
                      className="mt-2 rounded-md border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-50"
                    >
                      Add instalment
                    </button>
                    <p className="mt-2 text-xs text-slate-500">
                      Total:{" "}
                      {formatPaise(
                        instRows.reduce((sum, r) => sum + Math.round(Number(r.amount_rupees || 0) * 100), 0),
                      )}
                    </p>
                    {formError?.fields.instalments && (
                      <p className="mt-1 text-xs text-red-700">{formError.fields.instalments}</p>
                    )}
                  </div>
                );
              }
              const error = formError?.fields[field.key];
              if (field.type === "checkbox") {
                return (
                  <label key={field.key} className="flex items-center gap-2 self-end text-sm text-slate-700">
                    <input
                      type="checkbox"
                      checked={Boolean(values[field.key])}
                      onChange={(e) => setValues({ ...values, [field.key]: e.target.checked })}
                      className="h-4 w-4"
                    />
                    {field.label}
                  </label>
                );
              }
              return (
                <label key={field.key} className="block text-sm">
                  <span className="font-medium text-slate-700">
                    {field.label}
                    {field.required ? "" : " (optional)"}
                  </span>
                  <div className="mt-1">
                    {field.type === "select" && (
                      <select
                        value={String(values[field.key] ?? "")}
                        onChange={(e) => setValues({ ...values, [field.key]: e.target.value })}
                        className="input"
                      >
                        {(field.options ?? []).map((o) => (
                          <option key={o.value} value={o.value}>
                            {o.label}
                          </option>
                        ))}
                      </select>
                    )}
                    {field.type === "ref" && (
                      <select
                        value={String(values[field.key] ?? "")}
                        onChange={(e) => {
                          const next = { ...values, [field.key]: e.target.value };
                          if (field.key === "programme_id") next.intake_id = "";
                          setValues(next);
                        }}
                        className="input"
                      >
                        <option value="">Choose...</option>
                        {refOptions(field).map((option) => (
                          <option key={option.id} value={option.id}>
                            {field.refKind ? refLabel(field.refKind, option.id, refs) : option.name}
                          </option>
                        ))}
                      </select>
                    )}
                    {(field.type === "text" || field.type === "number") && (
                      <input
                        value={String(values[field.key] ?? "")}
                        inputMode={field.type === "number" ? "numeric" : undefined}
                        onChange={(e) => setValues({ ...values, [field.key]: e.target.value })}
                        className="input"
                      />
                    )}
                    {field.type === "date" && (
                      <input
                        type="date"
                        value={String(values[field.key] ?? "")}
                        onChange={(e) => setValues({ ...values, [field.key]: e.target.value })}
                        className="input"
                      />
                    )}
                  </div>
                  {field.hint && !error && <span className="mt-1 block text-xs text-slate-500">{field.hint}</span>}
                  {error && <span className="mt-1 block text-xs text-red-700">{error}</span>}
                </label>
              );
            })}
          </div>

          {formError && (
            <p role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {formError.message}
              {formError.code === "STALE_VERSION" ? " Reload the list, then edit again." : ""}
            </p>
          )}

          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={saving}
              className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {saving ? "Saving..." : editing ? "Save changes" : `Add ${activeDef.singular}`}
            </button>
            <button
              type="button"
              onClick={() => {
                setFormOpen(false);
                setEditing(null);
              }}
              className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {importOpen && (
        <form onSubmit={runImport} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Import {activeDef.title.toLowerCase()} from CSV</h2>
          <p className="mt-1 text-sm text-slate-600">
            The whole file is checked first. If one row has a problem, nothing is imported.
          </p>
          <p className="mt-2 rounded-md bg-slate-50 p-2 font-mono text-xs text-slate-700">
            Header: {activeDef.csv}
          </p>
          <details className="mt-2 text-xs text-slate-600">
            <summary className="cursor-pointer">Show an example</summary>
            <pre className="mt-1 overflow-x-auto rounded-md bg-slate-50 p-2 font-mono">{activeDef.csvExample}</pre>
          </details>
          <div className="mt-3 space-y-2">
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (file) setCsvText(await file.text());
              }}
              className="block text-sm text-slate-700"
            />
            <textarea
              value={csvText}
              onChange={(e) => setCsvText(e.target.value)}
              rows={5}
              placeholder={activeDef.csvExample}
              className="input font-mono text-xs"
            />
          </div>
          {importError && (
            <div role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              <p>{importError.message}</p>
              <ul className="mt-1 list-disc pl-5 text-xs">
                {Object.entries(importError.fields).map(([field, message]) => (
                  <li key={field}>
                    <span className="font-mono">{field}</span>: {message}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {importMessage && (
            <p className="mt-3 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900">
              {importMessage}
            </p>
          )}
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={importing || !csvText.trim()}
              className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {importing ? "Importing..." : "Import"}
            </button>
            <button
              type="button"
              onClick={() => setImportOpen(false)}
              className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {loading && items === null && <p className="text-sm text-slate-600">Loading {activeDef.title.toLowerCase()}...</p>}

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}

      {items !== null && items.length === 0 && !loading && !error && (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          No {activeDef.title.toLowerCase()} yet. Add one by form or import a CSV file.
        </p>
      )}

      {items !== null && items.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="min-w-[40rem] w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                {activeDef.columns.map((col) => (
                  <th key={col.key} className="px-4 py-2">
                    {col.label}
                  </th>
                ))}
                <th className="px-4 py-2"></th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className="border-t border-slate-100">
                  {activeDef.columns.map((col) => (
                    <td key={col.key} className="px-4 py-2 text-slate-700">
                      {cellText(col, item, refs)}
                    </td>
                  ))}
                  <td className="px-4 py-2 text-right">
                    <button
                      onClick={() => openEdit(item)}
                      className="rounded-md border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-50"
                    >
                      Edit
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {nextCursor && (
        <button
          onClick={() => void load(activeKey, query, nextCursor)}
          disabled={loading}
          className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
        >
          {loading ? "Loading..." : "Load more"}
        </button>
      )}
    </section>
  );
}
