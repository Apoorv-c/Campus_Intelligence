"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, Session } from "../../../lib/api";
import {
  CompareResult,
  errorText,
  kindName,
  Meeting,
  MoveOption,
  RepairChange,
  RepairResult,
  statusClass,
  statusName,
  Term,
  TimetableView,
  VersionSummary,
} from "../../../lib/timetable";

const DAYS = [
  { id: 1, name: "Monday" },
  { id: 2, name: "Tuesday" },
  { id: 3, name: "Wednesday" },
  { id: 4, name: "Thursday" },
  { id: 5, name: "Friday" },
];

type FilterBy = "section" | "teacher" | "room";

export default function TimetablePage() {
  const [session, setSession] = useState<Session | null>(null);
  const [terms, setTerms] = useState<Term[]>([]);
  const [termId, setTermId] = useState<string>("");
  const [versions, setVersions] = useState<VersionSummary[]>([]);
  const [versionId, setVersionId] = useState<string>("");
  const [view, setView] = useState<TimetableView | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [selectedConflicts, setSelectedConflicts] = useState<string[]>([]);
  const [changes, setChanges] = useState<RepairChange[]>([]);
  const [filterBy, setFilterBy] = useState<FilterBy>("section");
  const [filterId, setFilterId] = useState<string>("");
  const [onlyConflicts, setOnlyConflicts] = useState(false);
  const [selectedMeetingId, setSelectedMeetingId] = useState<string | null>(null);
  const [options, setOptions] = useState<MoveOption[]>([]);
  const [compareOther, setCompareOther] = useState<string>("");
  const [compareResult, setCompareResult] = useState<CompareResult | null>(null);
  const [downloadSection, setDownloadSection] = useState<string>("");
  const cancelled = useRef(false);

  const can = useCallback(
    (permission: string) => (session ? session.permissions.includes(permission) : false),
    [session],
  );

  const loadView = useCallback(async (id: string) => {
    if (!id) {
      setView(null);
      return;
    }
    const data = await api<TimetableView>(`/timetables/versions/${id}`);
    setView(data);
  }, []);

  const loadVersions = useCallback(
    async (tid: string, preferId?: string) => {
      if (!tid) {
        setVersions([]);
        return;
      }
      const data = await api<{ items: VersionSummary[] }>(`/timetables/versions?term_id=${tid}`);
      setVersions(data.items);
      setVersionId((current) => {
        if (preferId) return preferId;
        if (current && data.items.some((v) => v.id === current)) return current;
        return data.items[0]?.id ?? "";
      });
    },
    [],
  );

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const [me, termData] = await Promise.all([
          api<Session>("/auth/me"),
          api<{ items: Term[] }>("/timetables/terms"),
        ]);
        if (!live) return;
        setSession(me);
        setTerms(termData.items);
        setTermId(termData.items[0]?.id ?? "");
      } catch (err) {
        if (live) setError(errorText(err));
      } finally {
        if (live) setLoading(false);
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    if (!termId) return;
    setSelectedConflicts([]);
    setSelectedMeetingId(null);
    setOptions([]);
    setCompareResult(null);
    setChanges([]);
    loadVersions(termId).catch((err) => setError(errorText(err)));
  }, [termId, loadVersions]);

  useEffect(() => {
    if (!versionId) {
      setView(null);
      return;
    }
    setError(null);
    setSelectedConflicts([]);
    setSelectedMeetingId(null);
    setOptions([]);
    setCompareResult(null);
    loadView(versionId).catch((err) => setError(errorText(err)));
  }, [versionId, loadView]);

  useEffect(() => {
    if (!view) return;
    setDownloadSection((current) => current || view.sections[0]?.id || "");
    const list =
      filterBy === "section" ? view.sections : filterBy === "teacher" ? view.teachers : view.rooms;
    const ids = list.map((item) => item.id);
    setFilterId((current) => (current && ids.includes(current) ? current : ids[0] ?? ""));
  }, [view, filterBy]);

  const selectedMeeting = useMemo(
    () => view?.meetings.find((m) => m.id === selectedMeetingId) ?? null,
    [view, selectedMeetingId],
  );

  const entityList = useMemo(() => {
    if (!view) return [] as { id: string; label: string }[];
    if (filterBy === "section") return view.sections.map((s) => ({ id: s.id, label: s.label }));
    if (filterBy === "teacher") return view.teachers.map((t) => ({ id: t.id, label: `${t.name} (${t.employee_code})` }));
    return view.rooms.map((r) => ({ id: r.id, label: `${r.name} · ${kindName(r.kind)} · ${r.capacity} seats` }));
  }, [view, filterBy]);

  const visibleMeetings = useMemo(() => {
    if (!view) return [] as Meeting[];
    return view.meetings.filter((m) => {
      const matchFilter =
        filterBy === "section" ? m.section_id === filterId : filterBy === "teacher" ? m.teacher_id === filterId : m.room_id === filterId;
      return matchFilter && (!onlyConflicts || m.has_conflict);
    });
  }, [view, filterBy, filterId, onlyConflicts]);

  const periods = useMemo(() => {
    if (!view) return [] as number[];
    return Array.from(new Set(view.slots.map((s) => s.period))).sort((a, b) => a - b);
  }, [view]);

  const isDraft = view?.version.status === "draft";

  async function refreshAfterAction(preferId?: string) {
    await loadVersions(termId, preferId);
    if (preferId) {
      setVersionId(preferId);
      await loadView(preferId);
    } else if (versionId) {
      await loadView(versionId);
    }
  }

  async function newDraft() {
    setBusy("new");
    setError(null);
    setMessage(null);
    setChanges([]);
    try {
      const data = await api<TimetableView>("/timetables/versions", {
        method: "POST",
        body: { term_id: termId, from_version_id: versionId || undefined },
      });
      setMessage(data.message ?? `Version ${data.version.version_no} draft created.`);
      setVersionId(data.version.id);
      await loadVersions(termId, data.version.id);
      setView(data);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function generate() {
    if (!view) return;
    setBusy("generate");
    setError(null);
    setMessage(null);
    setChanges([]);
    cancelled.current = false;
    const total = view.meetings.length;
    try {
      const data = await api<{ message: string; view: TimetableView }>(
        `/timetables/versions/${view.version.id}/generate`,
        { method: "POST", body: {} },
      );
      if (cancelled.current) return;
      setView(data.view);
      setMessage(data.message);
      await loadVersions(termId, data.view.version.id);
    } catch (err) {
      if (!cancelled.current) setError(errorText(err));
    } finally {
      setBusy(null);
      void total;
    }
  }

  async function repairSelected() {
    if (!view || selectedConflicts.length === 0) return;
    setBusy("repair");
    setError(null);
    setMessage(null);
    setChanges([]);
    try {
      const data = await api<RepairResult>(
        `/timetables/versions/${view.version.id}/repairs`,
        {
          method: "POST",
          body: { conflict_ids: selectedConflicts, allow_split: true, max_changes: 2 },
          headers: { "Idempotency-Key": crypto.randomUUID() },
        },
      );
      setView(data.view);
      setVersionId(data.new_version.id);
      setSelectedConflicts([]);
      setChanges(data.changes);
      setMessage(data.message);
      await loadVersions(termId, data.new_version.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function submitVersion() {
    if (!view) return;
    setBusy("submit");
    setError(null);
    setMessage(null);
    try {
      const data = await api<{ message: string }>(`/timetables/versions/${view.version.id}/submit`, {
        method: "POST",
      });
      setMessage(data.message);
      await refreshAfterAction();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function approveVersion() {
    if (!view) return;
    setBusy("approve");
    setError(null);
    setMessage(null);
    try {
      const data = await api<{ message: string }>(`/timetables/versions/${view.version.id}/approve`, {
        method: "POST",
      });
      setMessage(data.message);
      await refreshAfterAction();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function publishVersion() {
    if (!view) return;
    setBusy("publish");
    setError(null);
    setMessage(null);
    try {
      const data = await api<{ message: string }>(`/timetables/versions/${view.version.id}/publish`, {
        method: "POST",
      });
      setMessage(data.message);
      await refreshAfterAction();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function checkNow() {
    if (!view) return;
    setBusy("check");
    setError(null);
    try {
      await api(`/timetables/versions/${view.version.id}/check`, { method: "POST" });
      await loadView(view.version.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  function pickMeeting(m: Meeting) {
    setSelectedMeetingId(m.id === selectedMeetingId ? null : m.id);
    setOptions([]);
  }

  async function loadOptions() {
    if (!selectedMeeting) return;
    setBusy("options");
    setError(null);
    try {
      const data = await api<{ options: MoveOption[] }>(`/timetables/meetings/${selectedMeeting.id}/options`);
      setOptions(data.options);
      if (data.options.length === 0) setMessage("No free slot for this meeting.");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function moveTo(option: MoveOption) {
    if (!selectedMeeting) return;
    setBusy("move");
    setError(null);
    setMessage(null);
    try {
      const data = await api<{ message: string }>(`/timetables/meetings/${selectedMeeting.id}/move`, {
        method: "POST",
        body: { slot_id: option.slot_id, room_id: option.room_id },
        version: selectedMeeting.version,
      });
      setMessage(data.message);
      setOptions([]);
      await loadView(view!.version.id);
      await loadVersions(termId, view!.version.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function toggleLock(meeting: Meeting) {
    setBusy("lock");
    setError(null);
    setMessage(null);
    try {
      const data = await api<{ message: string }>(`/timetables/meetings/${meeting.id}/lock`, {
        method: "POST",
        body: { locked: !meeting.locked },
        version: meeting.version,
      });
      setMessage(data.message);
      await loadView(view!.version.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function runCompare() {
    if (!view || !compareOther) return;
    setBusy("compare");
    setError(null);
    try {
      const data = await api<CompareResult>(
        `/timetables/versions/${view.version.id}/compare?other=${compareOther}`,
      );
      setCompareResult(data);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  function toggleConflict(id: string) {
    setSelectedConflicts((current) =>
      current.includes(id) ? current.filter((c) => c !== id) : [...current, id],
    );
  }

  function toggleAllConflicts() {
    if (!view) return;
    setSelectedConflicts((current) =>
      current.length === view.conflicts.length ? [] : view.conflicts.map((c) => c.id),
    );
  }

  if (loading) {
    return <p className="text-sm text-slate-600">Loading timetable...</p>;
  }

  const hasVersions = versions.length > 0;
  const emptyState = !view || view.meetings.length === 0;

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">TimeTable AI</h1>
          <p className="mt-1 text-sm text-slate-600">
            Build, repair and publish the timetable. Unpublished versions stay hidden from teachers.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-sm text-slate-700">
            Term{" "}
            <select
              value={termId}
              onChange={(e) => setTermId(e.target.value)}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900"
            >
              {terms.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm text-slate-700">
            Version{" "}
            <select
              value={versionId}
              onChange={(e) => setVersionId(e.target.value)}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900"
            >
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  v{v.version_no} · {statusName(v.status)} · {v.hard_conflicts} conflicts
                </option>
              ))}
            </select>
          </label>
        </div>
      </header>

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}
      {message && (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          {message}
        </p>
      )}
      {busy === "generate" && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border border-sky-200 bg-sky-50 p-3 text-sm text-sky-900">
          <span>
            Placing meetings: {view?.meetings.length ?? 0} of {view?.meetings.length ?? 0}
          </span>
          <button
            type="button"
            onClick={() => {
              cancelled.current = true;
              setBusy(null);
            }}
            className="rounded-md border border-sky-300 bg-white px-2 py-0.5 text-xs text-sky-900 hover:bg-sky-100"
          >
            Stop
          </button>
        </div>
      )}

      {!hasVersions && !loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          <p>Add sections and courses, then generate.</p>
          {can("timetable.edit") && (
            <button
              type="button"
              onClick={() => void newDraft()}
              disabled={busy !== null || !termId}
              className="mt-3 rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white hover:bg-slate-800 disabled:opacity-50"
            >
              New draft
            </button>
          )}
        </div>
      ) : view ? (
        <>
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-3">
            <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${statusClass(view.version.status)}`}>
              v{view.version.version_no} · {statusName(view.version.status)}
            </span>
            <span className="text-sm text-slate-600">
              {view.meetings.length} meetings · {view.hard_conflicts} hard conflicts · soft penalty{" "}
              {view.soft.total}
            </span>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {can("timetable.edit") && (
                <button
                  type="button"
                  onClick={() => void newDraft()}
                  disabled={busy !== null}
                  className="rounded-md border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  New draft
                </button>
              )}
              {can("timetable.generate") && view.version.status === "draft" && (
                <button
                  type="button"
                  onClick={() => void generate()}
                  disabled={busy !== null}
                  className="rounded-md bg-slate-900 px-3 py-1 text-sm text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  Generate
                </button>
              )}
              {view.version.status === "draft" && view.hard_conflicts === 0 && can("timetable.submit") && (
                <button
                  type="button"
                  onClick={() => void submitVersion()}
                  disabled={busy !== null}
                  className="rounded-md bg-slate-900 px-3 py-1 text-sm text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  Submit
                </button>
              )}
              {view.version.status === "submitted" && can("timetable.approve") && (
                <button
                  type="button"
                  onClick={() => void approveVersion()}
                  disabled={busy !== null}
                  className="rounded-md bg-slate-900 px-3 py-1 text-sm text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  Approve
                </button>
              )}
              {view.version.status === "approved" && can("timetable.publish") && (
                <button
                  type="button"
                  onClick={() => void publishVersion()}
                  disabled={busy !== null}
                  className="rounded-md bg-emerald-700 px-3 py-1 text-sm text-white hover:bg-emerald-800 disabled:opacity-50"
                >
                  Publish
                </button>
              )}
              {view.version.status === "draft" && (
                <button
                  type="button"
                  onClick={() => void checkNow()}
                  disabled={busy !== null}
                  className="rounded-md border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  Check rules
                </button>
              )}
            </div>
          </div>

          {emptyState && (
            <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
              Add sections and courses, then generate.
            </div>
          )}

          {changes.length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-sm font-semibold text-slate-900">Repair changes</h2>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-1 pr-3">Course / section</th>
                      <th className="py-1 pr-3">Group</th>
                      <th className="py-1 pr-3">Students</th>
                      <th className="py-1 pr-3">Slot</th>
                      <th className="py-1 pr-3">Room</th>
                      <th className="py-1 pr-3">Teacher</th>
                      <th className="py-1 pr-3">Load after</th>
                    </tr>
                  </thead>
                  <tbody className="text-slate-700">
                    {changes.map((c, i) => (
                      <tr key={`${c.meeting_id}-${i}`} className="border-t border-slate-100">
                        <td className="py-1 pr-3">Section {c.section}</td>
                        <td className="py-1 pr-3">{c.group}</td>
                        <td className="py-1 pr-3">{c.students}</td>
                        <td className="py-1 pr-3">{c.slot}</td>
                        <td className="py-1 pr-3">{c.room}</td>
                        <td className="py-1 pr-3">{c.teacher}</td>
                        <td className="py-1 pr-3">{c.load_after} h</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-3 text-sm">
            <div className="flex items-center gap-1">
              {(["section", "teacher", "room"] as FilterBy[]).map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setFilterBy(key)}
                  className={`rounded-md px-2 py-1 ${
                    filterBy === key ? "bg-slate-900 text-white" : "border border-slate-300 text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  By {key}
                </button>
              ))}
            </div>
            <select
              value={filterId}
              onChange={(e) => setFilterId(e.target.value)}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900"
            >
              {entityList.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-1 text-slate-700">
              <input
                type="checkbox"
                checked={onlyConflicts}
                onChange={(e) => setOnlyConflicts(e.target.checked)}
              />
              Only conflicts
            </label>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              <select
                value={downloadSection}
                onChange={(e) => setDownloadSection(e.target.value)}
                className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900"
              >
                {view.sections.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </select>
              {downloadSection && (
                <>
                  <a
                    href={`/api/v1/timetables/versions/${view.version.id}/sections/${downloadSection}/timetable.ics`}
                    className="rounded-md border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    ICS
                  </a>
                  <a
                    href={`/api/v1/timetables/versions/${view.version.id}/sections/${downloadSection}/timetable.pdf`}
                    className="rounded-md border border-slate-300 px-2 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    PDF
                  </a>
                </>
              )}
            </div>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
            <table className="w-full min-w-[900px] border-collapse text-sm">
              <thead>
                <tr>
                  <th className="w-24 border-b border-slate-200 p-2 text-left text-xs uppercase text-slate-500">Slot</th>
                  {DAYS.map((d) => (
                    <th key={d.id} className="border-b border-slate-200 p-2 text-left text-xs uppercase text-slate-500">
                      {d.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {periods.map((period) => (
                  <tr key={period}>
                    <td className="border-b border-slate-100 p-2 align-top text-xs text-slate-600">
                      <div className="font-medium text-slate-800">Period {period}</div>
                      {view.slots.find((s) => s.period === period)?.start_time}
                      <div>{view.slots.find((s) => s.period === period)?.end_time}</div>
                    </td>
                    {DAYS.map((d) => {
                      const cellMeetings = visibleMeetings.filter(
                        (m) => m.day_of_week === d.id && m.period === period,
                      );
                      return (
                        <td key={`${d.id}-${period}`} className="border-b border-l border-slate-100 p-1.5 align-top">
                          <div className="space-y-1">
                            {cellMeetings.map((m) => (
                              <button
                                key={m.id}
                                type="button"
                                onClick={() => pickMeeting(m)}
                                className={`block w-full rounded-md border p-1.5 text-left text-xs ${
                                  m.has_conflict
                                    ? "border-red-400 bg-red-50 ring-2 ring-red-500"
                                    : "border-slate-200 bg-slate-50 hover:bg-slate-100"
                                } ${selectedMeetingId === m.id ? "outline outline-2 outline-slate-900" : ""}`}
                              >
                                <div className="font-semibold text-slate-900">
                                  {m.course_code}
                                  {m.duration_hours === 2 ? " · 2 h" : ""}
                                  {m.locked ? " · locked" : ""}
                                </div>
                                <div className="text-slate-600">
                                  {filterBy === "section"
                                    ? `${m.teacher_name} · ${m.room_code}`
                                    : filterBy === "teacher"
                                      ? `Section ${m.section_name} · ${m.room_code}`
                                      : `Section ${m.section_name} · ${m.teacher_code}`}
                                </div>
                                <div className="text-slate-500">
                                  {m.group} · {m.students} students
                                </div>
                              </button>
                            ))}
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {selectedMeeting && (
            <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="font-semibold text-slate-900">
                    {selectedMeeting.course_code} {selectedMeeting.course_name}
                  </h2>
                  <p className="text-slate-600">
                    {selectedMeeting.section_label} · {selectedMeeting.group} · {selectedMeeting.students} students ·{" "}
                    {selectedMeeting.teacher_name} · {selectedMeeting.room_name} ({selectedMeeting.room_capacity} seats) ·{" "}
                    {selectedMeeting.slot_label} · {selectedMeeting.duration_hours} h
                  </p>
                  {selectedMeeting.has_conflict && (
                    <p className="mt-1 text-red-700">
                      {view.conflicts
                        .filter((c) => c.meeting_ids.includes(selectedMeeting.id))
                        .map((c) => c.message)
                        .join(" ")}
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {can("timetable.edit") && isDraft && (
                    <button
                      type="button"
                      onClick={() => void toggleLock(selectedMeeting)}
                      disabled={busy !== null}
                      className="rounded-md border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      {selectedMeeting.locked ? "Unlock" : "Lock"}
                    </button>
                  )}
                  {can("timetable.edit") && isDraft && !selectedMeeting.locked && (
                    <button
                      type="button"
                      onClick={() => void loadOptions()}
                      disabled={busy !== null}
                      className="rounded-md border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      Possible moves
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelectedMeetingId(null)}
                    className="rounded-md border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-50"
                  >
                    Close
                  </button>
                </div>
              </div>
              {options.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-2">
                  {options.map((o) => (
                    <button
                      key={`${o.slot_id}-${o.room_id}`}
                      type="button"
                      onClick={() => void moveTo(o)}
                      disabled={busy !== null}
                      className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      Move to {o.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">
                Conflicts ({view.conflicts.length})
              </h2>
              {view.conflicts.length > 0 && can("timetable.edit") && isDraft && (
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={toggleAllConflicts}
                    className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    {selectedConflicts.length === view.conflicts.length ? "Clear all" : "Select all"}
                  </button>
                  <button
                    type="button"
                    onClick={() => void repairSelected()}
                    disabled={busy !== null || selectedConflicts.length === 0}
                    className="rounded-md bg-slate-900 px-3 py-1 text-sm text-white hover:bg-slate-800 disabled:opacity-50"
                  >
                    Repair selected
                  </button>
                </div>
              )}
            </div>
            {view.conflicts.length === 0 ? (
              <p className="mt-2 text-sm text-slate-600">No hard conflicts.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {view.conflicts.map((c) => (
                  <li key={c.id} className="flex items-start gap-2 rounded-md border border-red-200 bg-red-50 p-2 text-sm">
                    {can("timetable.edit") && isDraft && (
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={selectedConflicts.includes(c.id)}
                        onChange={() => toggleConflict(c.id)}
                        aria-label={`Select conflict ${c.id}`}
                      />
                    )}
                    <div>
                      <div className="font-medium text-red-800">
                        {c.code} · {c.message}
                      </div>
                      <div className="text-xs text-red-700">{c.fix}</div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm">
            <h2 className="font-semibold text-slate-900">Compare versions</h2>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <select
                value={compareOther}
                onChange={(e) => setCompareOther(e.target.value)}
                className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900"
              >
                <option value="">Choose version</option>
                {versions
                  .filter((v) => v.id !== view.version.id)
                  .map((v) => (
                    <option key={v.id} value={v.id}>
                      v{v.version_no} · {statusName(v.status)}
                    </option>
                  ))}
              </select>
              <button
                type="button"
                onClick={() => void runCompare()}
                disabled={busy !== null || !compareOther}
                className="rounded-md border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                Compare
              </button>
            </div>
            {compareResult && (
              <div className="mt-3 space-y-1 text-slate-700">
                <p className="font-medium text-slate-900">
                  v{compareResult.from.version_no} to v{compareResult.to.version_no}: {compareResult.message}
                </p>
                {compareResult.added.length > 0 && (
                  <p><span className="font-medium text-emerald-700">Added:</span> {compareResult.added.join("; ")}</p>
                )}
                {compareResult.removed.length > 0 && (
                  <p><span className="font-medium text-red-700">Removed:</span> {compareResult.removed.join("; ")}</p>
                )}
                {compareResult.changed.length > 0 && (
                  <p><span className="font-medium text-amber-700">Changed:</span> {compareResult.changed.join("; ")}</p>
                )}
              </div>
            )}
          </div>
        </>
      ) : (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          Add sections and courses, then generate.
        </div>
      )}
    </section>
  );
}
