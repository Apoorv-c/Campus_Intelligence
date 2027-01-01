"use client";

import { useEffect, useMemo, useState } from "react";

import { api } from "../../../../lib/api";
import { errorText, Meeting, OwnTimetable } from "../../../../lib/timetable";

const DAYS = [
  { id: 1, name: "Monday" },
  { id: 2, name: "Tuesday" },
  { id: 3, name: "Wednesday" },
  { id: 4, name: "Thursday" },
  { id: 5, name: "Friday" },
];

export default function MyTimetablePage() {
  const [data, setData] = useState<OwnTimetable | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let live = true;
    api<OwnTimetable>("/timetables/me")
      .then((res) => {
        if (live) setData(res);
      })
      .catch((err) => {
        if (live) setError(errorText(err));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, []);

  const periods = useMemo(() => {
    const meetings = data?.meetings ?? [];
    const set = new Set<number>();
    for (const m of meetings) set.add(m.period);
    return Array.from(set).sort((a, b) => a - b);
  }, [data]);

  if (loading) return <p className="text-sm text-slate-600">Loading your timetable...</p>;
  if (error) {
    return (
      <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
        {error}
      </p>
    );
  }
  if (!data) return null;

  const hasPublished = data.version !== null;

  return (
    <section className="space-y-5">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">My timetable</h1>
        <p className="mt-1 text-sm text-slate-600">
          {data.teacher.full_name} ({data.teacher.employee_code})
          {data.term ? ` · ${data.term.name}` : ""}
          {data.version ? ` · published version ${data.version.version_no}` : ""}
        </p>
      </header>

      {!hasPublished || !hasPublished ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          {data.message ?? "No published timetable yet."}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <a
              href="/api/v1/timetables/me/timetable.ics"
              className="rounded-md border border-slate-300 bg-white px-3 py-1 text-slate-700 hover:bg-slate-50"
            >
              Download ICS
            </a>
            <a
              href="/api/v1/timetables/me/timetable.pdf"
              className="rounded-md border border-slate-300 bg-white px-3 py-1 text-slate-700 hover:bg-slate-50"
            >
              Download PDF
            </a>
            <span className="text-slate-600">
              {data.meetings.length} meetings in the published timetable
            </span>
          </div>

          {data.meetings.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
              {data.message ?? "No teaching meetings in the published timetable yet."}
            </div>
          ) : (
            <>
              <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
                <table className="w-full min-w-[800px] border-collapse text-sm">
                  <thead>
                    <tr>
                      <th className="w-24 border-b border-slate-200 p-2 text-left text-xs uppercase text-slate-500">
                        Period
                      </th>
                      {DAYS.map((d) => (
                        <th
                          key={d.id}
                          className="border-b border-slate-200 p-2 text-left text-xs uppercase text-slate-500"
                        >
                          {d.name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {periods.map((period) => (
                      <tr key={period}>
                        <td className="border-b border-slate-100 p-2 align-top text-xs font-medium text-slate-700">
                          Period {period}
                        </td>
                        {DAYS.map((d) => (
                          <td key={`${d.id}-${period}`} className="border-b border-l border-slate-100 p-1.5 align-top">
                            <div className="space-y-1">
                              {data.meetings
                                .filter((m: Meeting) => m.day_of_week === d.id && m.period === period)
                                .map((m) => (
                                  <div key={m.id} className="rounded-md border border-slate-200 bg-slate-50 p-1.5 text-xs">
                                    <div className="font-semibold text-slate-900">
                                      {m.course_code}
                                      {m.duration_hours === 2 ? " · 2 h" : ""}
                                    </div>
                                    <div className="text-slate-600">
                                      {m.section_label} · {m.group}
                                    </div>
                                    <div className="text-slate-500">{m.room_name}</div>
                                  </div>
                                ))}
                            </div>
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
                <table className="w-full text-left text-sm">
                  <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="p-2">Day</th>
                      <th className="p-2">Time</th>
                      <th className="p-2">Course</th>
                      <th className="p-2">Section</th>
                      <th className="p-2">Group</th>
                      <th className="p-2">Room</th>
                    </tr>
                  </thead>
                  <tbody className="text-slate-700">
                    {[...data.meetings]
                      .sort((a, b) => a.day_of_week - b.day_of_week || a.period - b.period)
                      .map((m) => (
                        <tr key={m.id} className="border-t border-slate-100">
                          <td className="p-2">{m.day_name}</td>
                          <td className="p-2">
                            {m.start_time} – {m.end_time}
                          </td>
                          <td className="p-2">
                            {m.course_code} {m.course_name}
                          </td>
                          <td className="p-2">Section {m.section_name}</td>
                          <td className="p-2">{m.group}</td>
                          <td className="p-2">{m.room_name}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}
    </section>
  );
}
