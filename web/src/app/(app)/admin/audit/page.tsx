"use client";

import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure, Paged } from "../../../../lib/api";
import { roleName } from "../../../../lib/roles";

type AuditItem = {
  id: string;
  created_at: string;
  actor_user_id: string | null;
  actor_name: string | null;
  actor_role: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  summary: string | null;
  data: Record<string, unknown>;
  request_id: string | null;
  ip: string | null;
};

const ENTITY_TYPES = [
  "",
  "session",
  "user",
  "programme",
  "intake",
  "section",
  "room",
  "teacher",
  "course",
  "fee_structure",
];

export default function AuditPage() {
  const [items, setItems] = useState<AuditItem[] | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [entityType, setEntityType] = useState("");
  const [actionInput, setActionInput] = useState("");
  const [action, setAction] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(
    async (cursor?: string) => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ page_size: "25" });
        if (entityType) params.set("entity_type", entityType);
        if (action.trim()) params.set("action", action.trim());
        if (cursor) params.set("cursor", cursor);
        const data = await api<Paged<AuditItem>>(`/audit?${params.toString()}`);
        setItems((prev) => (cursor ? [...(prev ?? []), ...data.items] : data.items));
        setNextCursor(data.next_cursor);
      } catch (err) {
        setError(err instanceof ApiFailure ? err.message : "Cannot load the audit history.");
        if (!cursor) setItems([]);
      } finally {
        setLoading(false);
      }
    },
    [entityType, action],
  );

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="space-y-5">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">Audit history</h1>
        <p className="mt-1 text-sm text-slate-600">
          Who did what and when. The log takes inserts only, so no entry can be changed or removed.
        </p>
      </header>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          setAction(actionInput);
        }}
        className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4"
      >
        <label className="text-sm">
          <span className="font-medium text-slate-700">Record type</span>
          <select
            value={entityType}
            onChange={(e) => {
              setEntityType(e.target.value);
              setOpenId(null);
            }}
            className="input mt-1"
          >
            {ENTITY_TYPES.map((type) => (
              <option key={type} value={type}>
                {type === "" ? "All" : type}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="font-medium text-slate-700">Action</span>
          <input
            value={actionInput}
            onChange={(e) => setActionInput(e.target.value)}
            placeholder="For example users.invited"
            className="input mt-1"
          />
        </label>
        <button
          type="submit"
          className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
        >
          Apply
        </button>
      </form>

      {loading && items === null && <p className="text-sm text-slate-600">Loading the audit history...</p>}

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}

      {items !== null && items.length === 0 && !loading && !error && (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          No audit entries match this filter.
        </p>
      )}

      {items !== null && items.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="min-w-[40rem] w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2">When</th>
                <th className="px-4 py-2">Who</th>
                <th className="px-4 py-2">Action</th>
                <th className="px-4 py-2">What happened</th>
              </tr>
            </thead>
            <tbody>
              {items.map((entry) => (
                <tr key={entry.id} className="border-t border-slate-100 align-top">
                  <td className="whitespace-nowrap px-4 py-2 text-slate-600">
                    {new Date(entry.created_at).toLocaleString()}
                  </td>
                  <td className="px-4 py-2 text-slate-700">
                    <div className="font-medium">{entry.actor_name ?? "System"}</div>
                    <div className="text-xs text-slate-500">
                      {entry.actor_role ? roleName(entry.actor_role) : "no role"}
                    </div>
                  </td>
                  <td className="px-4 py-2 font-mono text-xs text-slate-700">{entry.action}</td>
                  <td className="px-4 py-2 text-slate-700">
                    <div className="flex flex-wrap items-center gap-2">
                      <span>{entry.summary ?? "—"}</span>
                      {entry.request_id && (
                        <button
                          onClick={() => setOpenId(openId === entry.id ? null : entry.id)}
                          className="rounded-md border border-slate-300 px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-50"
                        >
                          {openId === entry.id ? "Hide details" : "Details"}
                        </button>
                      )}
                    </div>
                    {openId === entry.id && (
                      <dl className="mt-2 grid gap-1 rounded-md bg-slate-50 p-2 text-xs text-slate-600">
                        <div>
                          <dt className="inline font-medium">Request id: </dt>
                          <dd className="inline font-mono">{entry.request_id ?? "—"}</dd>
                        </div>
                        <div>
                          <dt className="inline font-medium">Record: </dt>
                          <dd className="inline font-mono">
                            {entry.entity_type}
                            {entry.entity_id ? ` ${entry.entity_id}` : ""}
                          </dd>
                        </div>
                        {Object.keys(entry.data ?? {}).length > 0 && (
                          <div>
                            <dt className="inline font-medium">Data: </dt>
                            <dd className="inline break-all font-mono">{JSON.stringify(entry.data)}</dd>
                          </div>
                        )}
                      </dl>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {nextCursor && (
        <button
          onClick={() => void load(nextCursor)}
          disabled={loading}
          className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
        >
          {loading ? "Loading..." : "Load more"}
        </button>
      )}
    </section>
  );
}
