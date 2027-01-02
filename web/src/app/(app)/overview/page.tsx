"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure, Session } from "../../../lib/api";
import {
  ApprovalItem,
  Overview,
  StuckItem,
  ageText,
  errorText,
  kindLabel,
  shortDateTime,
} from "../../../lib/overview";

export default function OverviewPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [rowError, setRowError] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setData(await api<Overview>("/overview"));
    } catch (err) {
      setError(errorText(err, "Cannot load the overview."));
    }
  }, []);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => undefined);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function approve(item: ApprovalItem) {
    if (!item.action) return;
    setBusyId(item.id);
    setRowError({});
    setMessage(null);
    try {
      await api<unknown>(item.action.path, {
        method: item.action.method || "POST",
        body: item.action.body ?? undefined,
      });
      setMessage(`${item.title}: approved.`);
      await load();
    } catch (err) {
      const text =
        err instanceof ApiFailure ? err.message : "The approval did not go through. Try again.";
      setRowError({ [item.id]: text });
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Registrar overview</h1>
          <p className="mt-1 text-sm text-slate-600">
            Pipeline by stage, the items that wait too long (with age and owner), and pending approvals you can
            approve right here.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <button
            onClick={() => void load()}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Refresh
          </button>
          <Link
            href="/reports"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Reports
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
      {!data && !error && <p className="text-sm text-slate-600">Loading the overview...</p>}

      {data && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-xs text-slate-500">Open enquiries</p>
              <p className="text-2xl font-semibold text-slate-900">{data.enquiries_open}</p>
            </div>
            {data.stages.map((stage) => (
              <div key={stage.key} className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-500">{stage.label}</p>
                <p className="text-2xl font-semibold text-slate-900">{stage.count}</p>
              </div>
            ))}
          </div>

          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Pending approvals</h2>
                <p className="text-xs text-slate-500">
                  {data.approvals_count} waiting. Simple items can be approved here; the normal rules and the audit
                  log still apply.
                </p>
              </div>
            </div>
            {data.approvals.length === 0 ? (
              <p className="mt-3 text-sm text-slate-600">No approval is waiting.</p>
            ) : (
              <ul className="mt-3 space-y-3">
                {data.approvals.map((item) => (
                  <li key={`${item.kind}-${item.id}`} className="rounded-lg border border-slate-200 p-3">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-slate-900">{item.title}</p>
                        <p className="text-xs text-slate-600">
                          {kindLabel(item.kind)} · {item.reference} · waiting {ageText(item.age_days, item.age_hours)} ·
                          owner {item.owner}
                        </p>
                        {item.detail && <p className="mt-1 text-sm text-slate-700">{item.detail}</p>}
                      </div>
                      <div className="flex shrink-0 flex-wrap items-center gap-2">
                        {item.can_approve && item.action ? (
                          <button
                            onClick={() => void approve(item)}
                            disabled={busyId === item.id}
                            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                          >
                            {busyId === item.id ? "Approving..." : "Approve"}
                          </button>
                        ) : (
                          <span className="text-xs text-slate-500">{item.blocked_reason}</span>
                        )}
                        <Link
                          href={item.link}
                          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
                        >
                          Open
                        </Link>
                      </div>
                    </div>
                    {rowError[item.id] && (
                      <p role="alert" className="mt-2 rounded-md border border-red-200 bg-red-50 p-2 text-sm text-red-800">
                        {rowError[item.id]}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Stuck list</h2>
              <p className="text-xs text-slate-500">
                Waiting longer than {data.stuck_after_days} day{data.stuck_after_days === 1 ? "" : "s"}. Oldest
                first, with the role that owns the next step.
              </p>
            </div>
            {data.stuck.length === 0 ? (
              <p className="mt-3 text-sm text-slate-600">Nothing is stuck. Every item is moving.</p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[720px] text-left text-sm">
                  <thead className="text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-1 pr-3">Item</th>
                      <th className="py-1 pr-3">Reference</th>
                      <th className="py-1 pr-3">Next step</th>
                      <th className="py-1 pr-3">Owner</th>
                      <th className="py-1 pr-3">Age</th>
                      <th className="py-1 pr-3">Since</th>
                      <th className="py-1" />
                    </tr>
                  </thead>
                  <tbody>
                    {data.stuck.map((item: StuckItem) => (
                      <tr key={`${item.kind}-${item.id ?? item.reference}`} className="border-t border-slate-100">
                        <td className="py-1.5 pr-3 text-slate-900">{item.title}</td>
                        <td className="py-1.5 pr-3 text-slate-700">{item.reference}</td>
                        <td className="py-1.5 pr-3 text-slate-700">{item.action}</td>
                        <td className="py-1.5 pr-3 text-slate-900">{item.owner}</td>
                        <td className="py-1.5 pr-3 font-medium text-amber-800">{ageText(item.age_days, item.age_hours)}</td>
                        <td className="py-1.5 pr-3 text-slate-600">{shortDateTime(item.since)}</td>
                        <td className="py-1.5">
                          <Link href={item.link} className="text-slate-700 underline hover:text-slate-900">
                            Open
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <p className="text-xs text-slate-500">
            Overview made {shortDateTime(data.generated_at)}. Outbox worker: {data.outbox.pending} pending,{" "}
            {data.outbox.processed} processed, {data.outbox.failed} failed.
          </p>
        </>
      )}
    </section>
  );
}
