"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, Session } from "../../../../lib/api";
import {
  errorText,
  exceptionBadge,
  MyWorkload,
  reasonLabel,
  shortDate,
} from "../../../../lib/faculty";

export default function MyWorkloadPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [data, setData] = useState<MyWorkload | null>(null);
  const [termId, setTermId] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Session>("/auth/me")
      .then(setSession)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    let live = true;
    setLoading(true);
    setError(null);
    const query = termId ? `?term_id=${termId}` : "";
    api<MyWorkload>(`/faculty/me${query}`)
      .then((result) => {
        if (!live) return;
        setData(result);
        if (!termId && result.term) setTermId(result.term.id);
      })
      .catch((err) => {
        if (!live) return;
        setError(errorText(err, "Cannot load your workload."));
        setData(null);
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [termId]);

  const canOpen = session?.permissions.includes("workload.read_own") ?? false;

  if (!session) return <p className="text-sm text-slate-600">Loading your workspace...</p>;

  if (!canOpen) {
    return (
      <section className="space-y-4">
        <header>
          <h1 className="text-2xl font-semibold text-slate-900">My workload</h1>
          <p className="mt-1 text-sm text-slate-600">This page is for teachers. Your role cannot open it.</p>
        </header>
        <Link href="/dashboard" className="inline-block rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50">
          Back to home
        </Link>
      </section>
    );
  }

  const load = data?.load;
  const scale = load ? Math.max(load.allowed_hours, load.total_hours, 1) : 1;
  const teachWidth = load ? Math.min(100, (load.teaching_hours / scale) * 100) : 0;
  const dutiesWidth = load ? Math.min(100 - teachWidth, (load.other_duties_hours / scale) * 100) : 0;
  const lineLeft = load ? Math.min(100, (load.allowed_hours / scale) * 100) : 0;
  const reasons = data?.unavailable_reasons ?? {};

  return (
    <section className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">My workload</h1>
          <p className="mt-1 text-sm text-slate-600">
            Your own teaching load for the term. Ask your Head of Department if something is not right.
          </p>
        </div>
        {data && data.terms.length > 0 && (
          <label className="block text-sm">
            <span className="font-medium text-slate-700">Term</span>
            <select className="input mt-1" value={termId} onChange={(e) => setTermId(e.target.value)}>
              {data.terms.map((term) => (
                <option key={term.id} value={term.id}>
                  {term.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}
      {loading && !data && <p className="text-sm text-slate-600">Loading your workload...</p>}

      {data && load && (
        <>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="text-base font-semibold text-slate-900">{data.teacher.full_name}</p>
                <p className="text-xs text-slate-500">
                  {data.teacher.employee_code}
                  {data.teacher.department ? ` · ${data.teacher.department}` : ""}
                  {data.term ? ` · ${data.term.name}` : ""}
                </p>
              </div>
              <div className="flex flex-wrap gap-1 text-xs">
                {load.above_limit && (
                  <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-red-800">
                    Above limit by {load.over_by_hours} h
                  </span>
                )}
                {!load.above_limit && load.active_exception && (
                  <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-amber-800">
                    Exception +{load.active_exception.extra_hours} h until {shortDate(load.active_exception.ends_on)}
                  </span>
                )}
              </div>
            </div>
            <div
              className="relative mt-3 h-4 w-full overflow-hidden rounded bg-slate-100"
              role="img"
              aria-label={`Load bar: teaching ${load.teaching_hours} hours, other duties ${load.other_duties_hours} hours, total ${load.total_hours} hours, limit ${load.allowed_hours} hours`}
            >
              <div className="absolute inset-y-0 left-0 bg-slate-800" style={{ width: `${teachWidth}%` }} />
              <div className="absolute inset-y-0 bg-amber-400" style={{ left: `${teachWidth}%`, width: `${dutiesWidth}%` }} />
              <div className="absolute inset-y-0 w-0.5 bg-red-600" style={{ left: `calc(${lineLeft}% - 1px)` }} />
            </div>
            <p className="mt-2 text-sm text-slate-700">
              Teaching {load.teaching_hours} h + other duties {load.other_duties_hours} h ={" "}
              <strong>{load.total_hours} h</strong> · Remaining <strong>{load.remaining_hours} h</strong> of{" "}
              {load.allowed_hours} h
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Weekly limit {load.weekly_limit_hours} h
              {load.active_exception
                ? ` + ${load.active_exception.extra_hours} h exception until ${shortDate(load.active_exception.ends_on)}`
                : ""}
              {data.teacher.other_duties_note ? ` · Other duties: ${data.teacher.other_duties_note}` : ""}
            </p>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-base font-semibold text-slate-900">My teaching this term</h2>
              {data.assignments.length === 0 ? (
                <p className="mt-2 text-sm text-slate-600">No teaching is assigned to you for this term.</p>
              ) : (
                <ul className="mt-2 divide-y divide-slate-100 text-sm">
                  {data.assignments.map((a) => (
                    <li key={a.assignment_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                      <span className="min-w-0">
                        <span className="font-medium text-slate-900">
                          {a.course_code} {a.course_name}
                        </span>
                        <span className="block text-xs text-slate-500">
                          {a.section_name ? `Section ${a.section_name} · ` : ""}Group {a.group_label} · {a.department}
                        </span>
                      </span>
                      <span className="text-xs text-slate-700">
                        {a.hours} h ·{" "}
                        <span className={a.status === "approved" ? "text-emerald-700" : "text-amber-700"}>{a.status}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-base font-semibold text-slate-900">My qualifications</h2>
              {data.qualifications.length === 0 ? (
                <p className="mt-2 text-sm text-slate-600">No qualification is approved yet.</p>
              ) : (
                <ul className="mt-2 flex flex-wrap gap-1.5">
                  {data.qualifications.map((q) => (
                    <li key={q.course_id} className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs text-slate-700">
                      {q.code} {q.name}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-base font-semibold text-slate-900">My unavailable times</h2>
              {data.teacher.unavailable.length === 0 ? (
                <p className="mt-2 text-sm text-slate-600">You have not reported unavailable times.</p>
              ) : (
                <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700">
                  {data.teacher.unavailable.map((slot, index) => (
                    <li key={index}>{slot.day} {slot.from} to {slot.to} · {reasons[slot.reason_category] ?? reasonLabel(slot.reason_category)}</li>
                  ))}
                </ul>
              )}
              <p className="mt-2 text-xs text-slate-500">Reason categories only; medical details are not stored.</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-base font-semibold text-slate-900">My load exceptions</h2>
              {data.exceptions.length === 0 ? (
                <p className="mt-2 text-sm text-slate-600">No load exception for this term.</p>
              ) : (
                <ul className="mt-2 space-y-2">
                  {data.exceptions.map((item) => {
                    const badge = exceptionBadge(item);
                    return (
                      <li key={item.id} className="rounded-lg border border-slate-200 p-2.5 text-sm">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium text-slate-900">
                            +{item.extra_hours} h until {shortDate(item.ends_on)}
                          </span>
                          <span className={`rounded-full border px-2 py-0.5 text-xs ${badge.tone}`}>{badge.label}</span>
                        </div>
                        <p className="mt-1 break-words text-xs text-slate-600">Reason: {item.reason}</p>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </div>

          <p className="text-xs text-slate-500">
            This page shows your load, not performance. There is no teacher ranking and no student feedback.
          </p>
        </>
      )}
    </section>
  );
}
