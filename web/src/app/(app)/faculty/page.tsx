"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { api, Session } from "../../../lib/api";
import {
  Board,
  Candidate,
  DAY_NAMES,
  errorText,
  exceptionBadge,
  groupTitle,
  isoPlusDays,
  LoadException,
  OpenGroup,
  Proposal,
  reasonLabel,
  shortDate,
  TeacherLoad,
  Term,
  UnavailableSlot,
} from "../../../lib/faculty";

function LoadBar({
  teaching,
  duties,
  total,
  allowed,
  limit,
}: {
  teaching: number;
  duties: number;
  total: number;
  allowed: number;
  limit: number;
}) {
  const scale = Math.max(allowed, total, 1);
  const teachWidth = Math.min(100, (teaching / scale) * 100);
  const dutiesWidth = Math.min(100 - teachWidth, (duties / scale) * 100);
  const lineLeft = Math.min(100, (allowed / scale) * 100);
  return (
    <div
      className="relative mt-2 h-4 w-full overflow-hidden rounded bg-slate-100"
      role="img"
      aria-label={`Load bar: teaching ${teaching} hours, other duties ${duties} hours, total ${total} hours, limit ${allowed} hours`}
    >
      <div className="absolute inset-y-0 left-0 bg-slate-800" style={{ width: `${teachWidth}%` }} />
      <div className="absolute inset-y-0 bg-amber-400" style={{ left: `${teachWidth}%`, width: `${dutiesWidth}%` }} />
      <div className="absolute inset-y-0 w-0.5 bg-red-600" style={{ left: `calc(${lineLeft}% - 1px)` }} />
      <span className="sr-only">Weekly limit line at {limit} hours</span>
    </div>
  );
}

export default function FacultyBoardPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [terms, setTerms] = useState<Term[] | null>(null);
  const [termId, setTermId] = useState("");
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [selectedGroupId, setSelectedGroupId] = useState<string | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [showProposal, setShowProposal] = useState(false);

  // Inline forms, one teacher or group at a time.
  const [excFor, setExcFor] = useState<string | null>(null);
  const [excExtra, setExcExtra] = useState("2");
  const [excReason, setExcReason] = useState("");
  const [excEnds, setExcEnds] = useState(isoPlusDays(30));
  const [editFor, setEditFor] = useState<string | null>(null);
  const [editDuties, setEditDuties] = useState("0");
  const [editNote, setEditNote] = useState("");
  const [editSlots, setEditSlots] = useState<UnavailableSlot[]>([]);
  const [qualFor, setQualFor] = useState<string | null>(null);
  const [qualCourse, setQualCourse] = useState("");
  const [newCourse, setNewCourse] = useState("");
  const [newSection, setNewSection] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const [newHours, setNewHours] = useState("");

  const canAssign = session?.permissions.includes("faculty.assign") ?? false;

  useEffect(() => {
    api<Session>("/auth/me")
      .then(setSession)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    api<{ items: Term[] }>("/faculty/terms")
      .then((data) => {
        setTerms(data.items);
        if (data.items.length > 0) setTermId((current) => current || data.items[0].id);
      })
      .catch((err) => {
        setTerms([]);
        setError(errorText(err, "Cannot load the terms."));
      });
  }, []);

  const loadBoard = useCallback(async (id: string) => {
    if (!id) return;
    setLoading(true);
    try {
      const data = await api<Board>(`/faculty/terms/${id}/workload`);
      setBoard(data);
      setSelectedGroupId((current) =>
        current && data.open_groups.some((g) => g.assignment_id === current) ? current : null,
      );
    } catch (err) {
      setError(errorText(err, "Cannot load the workload board."));
      setBoard(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (termId) void loadBoard(termId);
  }, [termId, loadBoard]);

  const reload = useCallback(async () => {
    await loadBoard(termId);
  }, [loadBoard, termId]);

  async function loadProposal() {
    setBusy("proposal");
    setError(null);
    setMessage(null);
    try {
      const data = await api<Proposal>(`/faculty/terms/${termId}/proposal`);
      setProposal(data);
      setShowProposal(true);
    } catch (err) {
      setError(errorText(err, "Cannot build the proposal."));
    } finally {
      setBusy(null);
    }
  }

  async function assign(groupId: string, teacherId: string) {
    setBusy(`assign-${groupId}`);
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ message: string }>(`/faculty/assignments/${groupId}/assign`, {
        method: "POST",
        body: { teacher_id: teacherId },
      });
      setMessage(result.message);
      await reload();
      if (showProposal) {
        try {
          const fresh = await api<Proposal>(`/faculty/terms/${termId}/proposal`);
          setProposal(fresh);
        } catch {
          // The board is still current; the proposal can be opened again.
        }
      }
    } catch (err) {
      setError(errorText(err, "Cannot assign this teacher."));
    } finally {
      setBusy(null);
    }
  }

  async function approveAllocation() {
    setBusy("approve");
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ message: string }>(`/faculty/terms/${termId}/allocation/approve`, {
        method: "POST",
      });
      setMessage(result.message);
      await reload();
      if (showProposal) setShowProposal(false);
    } catch (err) {
      setError(errorText(err, "Cannot approve the allocation."));
    } finally {
      setBusy(null);
    }
  }

  function openException(teacher: TeacherLoad, extra?: number) {
    setExcFor(teacher.teacher_id);
    setExcExtra(String(extra && extra > 0 ? extra : 2));
    setExcReason("");
    setExcEnds(isoPlusDays(30));
    setEditFor(null);
    setQualFor(null);
  }

  async function submitException(teacherId: string) {
    setBusy(`exception-${teacherId}`);
    setError(null);
    setMessage(null);
    const extra = Number(excExtra);
    if (!Number.isInteger(extra) || extra < 1 || extra > 20) {
      setError("Extra hours must be a whole number between 1 and 20.");
      setBusy(null);
      return;
    }
    if (excReason.trim().length < 3) {
      setError("Give a short reason (at least 3 characters).");
      setBusy(null);
      return;
    }
    try {
      const result = await api<{ message: string }>("/faculty/load-exceptions", {
        method: "POST",
        body: {
          teacher_id: teacherId,
          term_id: termId,
          extra_hours: extra,
          reason: excReason.trim(),
          ends_on: excEnds,
        },
      });
      setMessage(result.message);
      setExcFor(null);
      await reload();
    } catch (err) {
      setError(errorText(err, "Cannot request this exception."));
    } finally {
      setBusy(null);
    }
  }

  async function decideException(id: string, decision: "approve" | "reject") {
    setBusy(`decide-${id}`);
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ message: string }>(`/faculty/load-exceptions/${id}/decision`, {
        method: "POST",
        body: { decision },
      });
      setMessage(result.message);
      await reload();
    } catch (err) {
      setError(errorText(err, "Cannot decide this exception."));
    } finally {
      setBusy(null);
    }
  }

  function openTeacherEdit(teacher: TeacherLoad) {
    setEditFor(teacher.teacher_id);
    setEditDuties(String(teacher.other_duties_hours));
    setEditNote(teacher.other_duties_note ?? "");
    setEditSlots(teacher.unavailable.map((slot) => ({ ...slot })));
    setExcFor(null);
    setQualFor(null);
  }

  async function saveTeacher(teacher: TeacherLoad) {
    setBusy(`edit-${teacher.teacher_id}`);
    setError(null);
    setMessage(null);
    const duties = Number(editDuties);
    if (!Number.isInteger(duties) || duties < 0 || duties > 20) {
      setError("Other duties must be a whole number between 0 and 20.");
      setBusy(null);
      return;
    }
    try {
      const result = await api<{ message: string }>(`/faculty/teachers/${teacher.teacher_id}`, {
        method: "PATCH",
        version: teacher.version,
        body: {
          other_duties_hours: duties,
          other_duties_note: editNote.trim() ? editNote.trim() : null,
          unavailable: editSlots,
        },
      });
      setMessage(result.message);
      setEditFor(null);
      await reload();
    } catch (err) {
      setError(errorText(err, "Cannot save this teacher."));
    } finally {
      setBusy(null);
    }
  }

  async function addQualification(teacher: TeacherLoad) {
    if (!qualCourse) {
      setError("Choose a course first.");
      return;
    }
    setBusy(`qual-${teacher.teacher_id}`);
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ message: string }>(`/faculty/teachers/${teacher.teacher_id}/qualifications`, {
        method: "POST",
        body: { course_id: qualCourse },
      });
      setMessage(result.message);
      setQualCourse("");
      await reload();
    } catch (err) {
      setError(errorText(err, "Cannot add this qualification."));
    } finally {
      setBusy(null);
    }
  }

  async function revokeQualification(teacher: TeacherLoad, courseId: string, code: string) {
    setBusy(`revoke-${teacher.teacher_id}-${courseId}`);
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ message: string }>(
        `/faculty/teachers/${teacher.teacher_id}/qualifications/${courseId}/revoke`,
        { method: "POST" },
      );
      setMessage(result.message);
      await reload();
    } catch (err) {
      setError(errorText(err, `Cannot remove ${code}.`));
    } finally {
      setBusy(null);
    }
  }

  async function addGroup() {
    if (!newCourse || !newLabel.trim()) {
      setError("Choose a course and type a group label.");
      return;
    }
    setBusy("add-group");
    setError(null);
    setMessage(null);
    try {
      const body: Record<string, unknown> = {
        course_id: newCourse,
        group_label: newLabel.trim(),
      };
      if (newSection) body.section_id = newSection;
      if (newHours.trim() !== "") body.hours = Number(newHours);
      const result = await api<{ message: string }>(`/faculty/terms/${termId}/assignments`, {
        method: "POST",
        body,
      });
      setMessage(result.message);
      setNewLabel("");
      setNewHours("");
      await reload();
    } catch (err) {
      setError(errorText(err, "Cannot add this course group."));
    } finally {
      setBusy(null);
    }
  }

  if (!session) {
    return <p className="text-sm text-slate-600">Loading your workspace...</p>;
  }

  if (!canAssign) {
    return (
      <section className="space-y-4">
        <header>
          <h1 className="text-2xl font-semibold text-slate-900">Faculty workload</h1>
          <p className="mt-1 text-sm text-slate-600">
            This board is for the Head of Department. Your role cannot open it.
          </p>
        </header>
        <Link href="/dashboard" className="inline-block rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50">
          Back to home
        </Link>
      </section>
    );
  }

  const selectedGroup: OpenGroup | null =
    board && selectedGroupId ? board.open_groups.find((g) => g.assignment_id === selectedGroupId) ?? null : null;
  const reasons = board?.unavailable_reasons ?? {};
  const approvedLocked = board?.allocation_approved ?? false;

  return (
    <section className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Faculty workload</h1>
          <p className="mt-1 text-sm text-slate-600">
            Allocate teaching fairly. Total load is teaching hours plus other duties. The red line marks the limit.
            Only your department is shown.
          </p>
        </div>
        {board && (
          <div className="flex flex-wrap items-end gap-2 text-sm">
            <label className="block">
              <span className="font-medium text-slate-700">Term</span>
              <select
                className="input mt-1"
                value={termId}
                onChange={(e) => {
                  setTermId(e.target.value);
                  setMessage(null);
                  setError(null);
                  setShowProposal(false);
                  setProposal(null);
                  setSelectedGroupId(null);
                }}
              >
                {(terms ?? []).map((term) => (
                  <option key={term.id} value={term.id}>
                    {term.name}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => void loadProposal()}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              Propose
            </button>
            <button
              type="button"
              disabled={busy !== null || approvedLocked}
              onClick={() => void approveAllocation()}
              className="rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              Approve allocation
            </button>
            <a
              href={`/api/v1/faculty/assignments.csv?term_id=${termId}&purpose=${encodeURIComponent("Workload board export")}`}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Export list (CSV)
            </a>
          </div>
        )}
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

      {terms && terms.length === 0 && (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          No term exists yet. Add a term first, then add the course groups that need a teacher.
        </p>
      )}

      {loading && !board && (
        <div className="space-y-3">
          <p className="text-sm text-slate-600">Loading the workload board...</p>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="rounded-xl border border-slate-200 bg-white p-4" style={{ animationDelay: `${i * 120}ms` }}>
              <div className="h-4 w-40 animate-pulse rounded bg-slate-200" />
              <div className="mt-3 h-4 w-full animate-pulse rounded bg-slate-100" />
            </div>
          ))}
        </div>
      )}

      {board && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="rounded-full border border-slate-200 bg-white px-3 py-1 text-slate-700">
              {board.department} · {board.term.name}
            </span>
            {board.allocation_approved ? (
              <span className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-emerald-800">
                Allocation approved
              </span>
            ) : (
              <span className="rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-amber-800">
                Allocation not approved yet
              </span>
            )}
            <span className="rounded-full border border-slate-200 bg-white px-3 py-1 text-slate-700">
              Open groups: {board.open_group_count} of {board.group_count}
            </span>
          </div>

          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            {/* Left: load bars */}
            <div className="space-y-3">
              <h2 className="text-base font-semibold text-slate-900">Load by teacher</h2>
              {board.teachers.length === 0 && (
                <p className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-600">
                  No teacher belongs to {board.department} yet.
                </p>
              )}
              {board.teachers.map((t) => {
                const qualified = selectedGroup
                  ? t.qualified_courses.some((q) => q.course_id === selectedGroup.course_id)
                  : false;
                const cardTone = !selectedGroup
                  ? "border-slate-200"
                  : qualified
                    ? "border-sky-400 ring-2 ring-sky-200"
                    : "border-slate-200 opacity-70";
                const openExc = excFor === t.teacher_id;
                const openEdit = editFor === t.teacher_id;
                const openQual = qualFor === t.teacher_id;
                return (
                  <article key={t.teacher_id} className={`rounded-xl border bg-white p-4 ${cardTone}`}>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-slate-900">
                          {t.full_name}{" "}
                          <span className="font-normal text-slate-500">({t.employee_code})</span>
                        </p>
                        <p className="text-xs text-slate-500">
                          Limit {t.weekly_limit_hours} h
                          {t.active_exception
                            ? ` + ${t.active_exception.extra_hours} h exception until ${shortDate(t.active_exception.ends_on)}`
                            : ""}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-1 text-xs">
                        {!t.is_active && (
                          <span className="rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-slate-700">
                            Inactive
                          </span>
                        )}
                        {t.above_limit && (
                          <span className="rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-red-800">
                            Above limit by {t.over_by_hours} h
                          </span>
                        )}
                        {!t.above_limit && t.active_exception && (
                          <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-amber-800">
                            Exception
                          </span>
                        )}
                      </div>
                    </div>

                    <LoadBar
                      teaching={t.teaching_hours}
                      duties={t.other_duties_hours}
                      total={t.total_hours}
                      allowed={t.allowed_hours}
                      limit={t.allowed_hours}
                    />
                    <p className="mt-1.5 text-sm text-slate-700">
                      Teaching {t.teaching_hours} h + other duties {t.other_duties_hours} h ={" "}
                      <strong>{t.total_hours} h</strong> · Remaining{" "}
                      <strong>{t.remaining_hours} h</strong> of {t.allowed_hours} h
                      <span className="ml-2 inline-flex items-center gap-1 text-xs text-slate-500">
                        <span className="inline-block h-2 w-2 rounded-sm bg-slate-800" /> teaching
                        <span className="ml-1 inline-block h-2 w-2 rounded-sm bg-amber-400" /> duties
                        <span className="ml-1 inline-block h-2 w-0.5 bg-red-600" /> limit line
                      </span>
                    </p>
                    {selectedGroup && (
                      <p className={`mt-1 text-xs ${qualified ? "text-sky-800" : "text-slate-500"}`}>
                        {qualified
                          ? `Qualified for ${selectedGroup.course_name}. After this group: ${t.total_hours + selectedGroup.hours} h.`
                          : `Not qualified for ${selectedGroup.course_name}.`}
                      </p>
                    )}
                    {t.other_duties_note && (
                      <p className="mt-1 break-words text-xs text-slate-500">Other duties: {t.other_duties_note}</p>
                    )}
                    {t.unavailable.length > 0 && (
                      <ul className="mt-1 space-y-0.5 text-xs text-slate-500">
                        {t.unavailable.map((slot, index) => (
                          <li key={index}>Unavailable: {slot.day} {slot.from}–{slot.to} · {reasons[slot.reason_category] ?? reasonLabel(slot.reason_category)}</li>
                        ))}
                      </ul>
                    )}
                    {t.assignments.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {t.assignments.map((a) => (
                          <span key={a.assignment_id} className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">
                            {a.course_code} {a.section_name ? `Sec ${a.section_name} ` : ""}· {a.group_label} · {a.hours} h
                          </span>
                        ))}
                      </div>
                    )}
                    {t.qualified_courses.length > 0 && (
                      <p className="mt-2 text-xs text-slate-500">
                        Qualified: {t.qualified_courses.map((q) => q.code).join(", ")}
                      </p>
                    )}

                    {!approvedLocked && (
                      <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-100 pt-3 text-xs">
                        <button
                          type="button"
                          onClick={() => (openExc ? setExcFor(null) : openException(t))}
                          className="rounded-md border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                        >
                          Request exception
                        </button>
                        <button
                          type="button"
                          onClick={() => (openEdit ? setEditFor(null) : openTeacherEdit(t))}
                          className="rounded-md border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                        >
                          Duties and unavailability
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setQualFor(openQual ? null : t.teacher_id);
                            setQualCourse("");
                            setExcFor(null);
                            setEditFor(null);
                          }}
                          className="rounded-md border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50"
                        >
                          Qualifications
                        </button>
                      </div>
                    )}

                    {openExc && (
                      <div className="mt-3 space-y-2 rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-sm">
                        <p className="font-medium text-amber-900">Request a load exception for {t.full_name}</p>
                        <div className="grid gap-2 sm:grid-cols-3">
                          <label className="block text-xs">
                            <span className="font-medium text-slate-700">Extra hours (1 to 20)</span>
                            <input
                              className="input mt-1"
                              type="number"
                              min={1}
                              max={20}
                              value={excExtra}
                              onChange={(e) => setExcExtra(e.target.value)}
                            />
                          </label>
                          <label className="block text-xs">
                            <span className="font-medium text-slate-700">Last day</span>
                            <input className="input mt-1" type="date" value={excEnds} onChange={(e) => setExcEnds(e.target.value)} />
                          </label>
                          <label className="block text-xs sm:col-span-3">
                            <span className="font-medium text-slate-700">Reason</span>
                            <input
                              className="input mt-1"
                              value={excReason}
                              onChange={(e) => setExcReason(e.target.value)}
                              placeholder="Laboratory groups until a new teacher joins"
                            />
                          </label>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => void submitException(t.teacher_id)}
                            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                          >
                            Send request
                          </button>
                          <button
                            type="button"
                            onClick={() => setExcFor(null)}
                            className="rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-white"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}

                    {openEdit && (
                      <div className="mt-3 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
                        <p className="font-medium text-slate-800">Other duties and unavailable times: {t.full_name}</p>
                        <div className="grid gap-2 sm:grid-cols-3">
                          <label className="block text-xs">
                            <span className="font-medium text-slate-700">Other duties (0 to 20 h)</span>
                            <input
                              className="input mt-1"
                              type="number"
                              min={0}
                              max={20}
                              value={editDuties}
                              onChange={(e) => setEditDuties(e.target.value)}
                            />
                          </label>
                          <label className="block text-xs sm:col-span-2">
                            <span className="font-medium text-slate-700">What the duties are</span>
                            <input
                              className="input mt-1"
                              value={editNote}
                              onChange={(e) => setEditNote(e.target.value)}
                              placeholder="Examination cell"
                            />
                          </label>
                        </div>
                        <div className="space-y-2">
                          <p className="text-xs font-medium text-slate-700">Unavailable times (reason category only, no details)</p>
                          {editSlots.map((slot, index) => (
                            <div key={index} className="grid gap-2 sm:grid-cols-[1.2fr_0.8fr_0.8fr_1.2fr_auto]">
                              <select
                                className="input"
                                value={slot.day}
                                onChange={(e) => {
                                  const next = editSlots.map((s, i) => (i === index ? { ...s, day: e.target.value } : s));
                                  setEditSlots(next);
                                }}
                                aria-label="Day"
                              >
                                {DAY_NAMES.map((day) => (
                                  <option key={day} value={day}>
                                    {day}
                                  </option>
                                ))}
                              </select>
                              <input
                                className="input"
                                type="time"
                                value={slot.from}
                                onChange={(e) => {
                                  const next = editSlots.map((s, i) => (i === index ? { ...s, from: e.target.value } : s));
                                  setEditSlots(next);
                                }}
                                aria-label="From"
                              />
                              <input
                                className="input"
                                type="time"
                                value={slot.to}
                                onChange={(e) => {
                                  const next = editSlots.map((s, i) => (i === index ? { ...s, to: e.target.value } : s));
                                  setEditSlots(next);
                                }}
                                aria-label="To"
                              />
                              <select
                                className="input"
                                value={slot.reason_category}
                                onChange={(e) => {
                                  const next = editSlots.map((s, i) =>
                                    i === index ? { ...s, reason_category: e.target.value } : s,
                                  );
                                  setEditSlots(next);
                                }}
                                aria-label="Reason category"
                              >
                                {Object.entries(reasons).map(([code, label]) => (
                                  <option key={code} value={code}>
                                    {label}
                                  </option>
                                ))}
                              </select>
                              <button
                                type="button"
                                onClick={() => setEditSlots(editSlots.filter((_, i) => i !== index))}
                                className="rounded-md border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-white"
                              >
                                Remove
                              </button>
                            </div>
                          ))}
                          <button
                            type="button"
                            onClick={() =>
                              setEditSlots([
                                ...editSlots,
                                { day: "Friday", from: "14:00", to: "18:00", reason_category: "official_duty" },
                              ])
                            }
                            className="rounded-md border border-slate-300 px-2.5 py-1 text-xs text-slate-700 hover:bg-white"
                          >
                            Add a time
                          </button>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => void saveTeacher(t)}
                            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                          >
                            Save teacher data
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditFor(null)}
                            className="rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-white"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}

                    {openQual && (
                      <div className="mt-3 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
                        <p className="font-medium text-slate-800">Qualified courses for {t.full_name}</p>
                        {t.qualified_courses.length === 0 ? (
                          <p className="text-xs text-slate-500">No qualification is approved yet.</p>
                        ) : (
                          <ul className="flex flex-wrap gap-1.5">
                            {t.qualified_courses.map((q) => (
                              <li key={q.course_id} className="flex items-center gap-1 rounded-full border border-slate-200 bg-white px-2 py-0.5 text-xs text-slate-700">
                                {q.code} {q.name}
                                <button
                                  type="button"
                                  disabled={busy !== null}
                                  onClick={() => void revokeQualification(t, q.course_id, q.code)}
                                  className="ml-1 text-slate-400 hover:text-red-700 disabled:opacity-60"
                                  aria-label={`Remove ${q.code}`}
                                >
                                  ×
                                </button>
                              </li>
                            ))}
                          </ul>
                        )}
                        <div className="flex flex-wrap items-end gap-2">
                          <label className="block min-w-[200px] flex-1 text-xs">
                            <span className="font-medium text-slate-700">Approve a course</span>
                            <select className="input mt-1" value={qualCourse} onChange={(e) => setQualCourse(e.target.value)}>
                              <option value="">Choose a course</option>
                              {board.courses
                                .filter((c) => !t.qualified_courses.some((q) => q.course_id === c.course_id))
                                .map((c) => (
                                  <option key={c.course_id} value={c.course_id}>
                                    {c.code} {c.name}
                                  </option>
                                ))}
                            </select>
                          </label>
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => void addQualification(t)}
                            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                          >
                            Add qualification
                          </button>
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>

            {/* Right: open groups, proposal and exceptions */}
            <div className="space-y-4">
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-semibold text-slate-900">Courses without a teacher</h2>
                  <span className="text-xs text-slate-500">{board.open_group_count} open</span>
                </div>
                {board.open_groups.length === 0 ? (
                  <p className="mt-3 text-sm text-slate-600">
                    {board.group_count === 0
                      ? "No course groups exist for this term yet. Add one below."
                      : "All courses have a teacher."}
                  </p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {board.open_groups.map((g) => {
                      const active = selectedGroupId === g.assignment_id;
                      return (
                        <li key={g.assignment_id}>
                          <button
                            type="button"
                            onClick={() => setSelectedGroupId(active ? null : g.assignment_id)}
                            className={`w-full rounded-lg border px-3 py-2 text-left text-sm ${
                              active ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-white text-slate-800 hover:bg-slate-50"
                            }`}
                          >
                            <span className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-medium">
                                {g.course_code} {g.course_name}
                              </span>
                              <span className="text-xs">
                                {g.section_name ? `Section ${g.section_name} · ` : ""}Group {g.group_label} · {g.hours} h
                              </span>
                            </span>
                            {g.nobody_qualified && (
                              <span className={`mt-1 inline-block rounded-full border px-2 py-0.5 text-xs ${active ? "border-white/40 text-white" : "border-red-200 bg-red-50 text-red-800"}`}>
                                Nobody qualified
                              </span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}

                {selectedGroup && (
                  <div className="mt-4 border-t border-slate-100 pt-3">
                    <h3 className="text-sm font-semibold text-slate-900">{groupTitle(selectedGroup)} · {selectedGroup.hours} h</h3>
                    {selectedGroup.nobody_qualified ? (
                      <div role="alert" className="mt-2 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
                        <p className="font-medium">Nobody is qualified for {selectedGroup.course_name}.</p>
                        <p className="mt-1 text-xs">Options:</p>
                        <ul className="mt-1 list-disc pl-5 text-xs">
                          {selectedGroup.gap_options.map((option) => (
                            <li key={option}>{option}</li>
                          ))}
                        </ul>
                      </div>
                    ) : (
                      <div className="mt-2 space-y-2">
                        <p className="text-xs text-slate-500">
                          Qualified teachers with present hours and the result after this group. Limit and qualification
                          are checked by the server.
                        </p>
                        {selectedGroup.candidates.map((c: Candidate) => (
                          <div key={c.teacher_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm">
                            <div className="min-w-0">
                              <p className="font-medium text-slate-900">{c.full_name}</p>
                              <p className="text-xs text-slate-600">
                                Now {c.total_hours} h of {c.allowed_hours} h · remaining {c.remaining_hours} h
                              </p>
                            </div>
                            <div className="flex flex-wrap items-center gap-2">
                              <span className={`rounded-full border px-2 py-0.5 text-xs ${c.fits ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-red-200 bg-red-50 text-red-800"}`}>
                                After: {c.total_after_hours} h
                                {c.fits ? "" : ` · over by ${c.total_after_hours - c.allowed_hours} h`}
                              </span>
                              {!approvedLocked &&
                                (c.fits ? (
                                  <button
                                    type="button"
                                    disabled={busy !== null}
                                    onClick={() => void assign(selectedGroup.assignment_id, c.teacher_id)}
                                    className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                                  >
                                    Assign
                                  </button>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      const teacher = board.teachers.find((t) => t.teacher_id === c.teacher_id);
                                      if (teacher) openException(teacher, c.needs_extra_hours);
                                    }}
                                    className="rounded-md border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
                                  >
                                    Request exception
                                  </button>
                                ))}
                            </div>
                          </div>
                        ))}
                        {selectedGroup.none_fits && selectedGroup.message && (
                          <p className="rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900">
                            {selectedGroup.message}
                          </p>
                        )}
                        {approvedLocked && (
                          <p className="text-xs text-slate-500">
                            The allocation is approved. Ask the registrar to reopen it for a change.
                          </p>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {showProposal && proposal && (
                <div className="rounded-xl border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-base font-semibold text-slate-900">Two options for the open groups</h2>
                    <button
                      type="button"
                      onClick={() => setShowProposal(false)}
                      className="rounded-md border border-slate-300 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                    >
                      Close
                    </button>
                  </div>
                  {proposal.open_group_count === 0 ? (
                    <p className="mt-2 text-sm text-slate-600">All courses have a teacher.</p>
                  ) : (
                    <div className="mt-3 grid gap-3 sm:grid-cols-2">
                      {proposal.options.map((option) => (
                        <div key={option.key} className="rounded-lg border border-slate-200 p-3">
                          <p className="text-sm font-semibold text-slate-900">{option.title}</p>
                          <p className="mt-0.5 text-xs text-slate-500">{option.note}</p>
                          {option.lines.length === 0 && option.unassigned.length === 0 && (
                            <p className="mt-2 text-sm text-slate-600">All courses have a teacher.</p>
                          )}
                          <ul className="mt-2 space-y-2">
                            {option.lines.map((line) => (
                              <li key={`${option.key}-${line.assignment_id}`} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                                <span className="min-w-0">
                                  <span className="font-medium text-slate-900">
                                    {line.course_code} Group {line.group_label}
                                  </span>{" "}
                                  → {line.teacher_name}{" "}
                                  <span className="text-xs text-slate-500">(after: {line.total_after_hours} h)</span>
                                </span>
                                {!approvedLocked && (
                                  <button
                                    type="button"
                                    disabled={busy !== null}
                                    onClick={() => void assign(line.assignment_id, line.teacher_id)}
                                    className="rounded-md border border-slate-300 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                                  >
                                    Assign
                                  </button>
                                )}
                              </li>
                            ))}
                          </ul>
                          {option.unassigned.length > 0 && (
                            <ul className="mt-2 space-y-2">
                              {option.unassigned.map((gap) => (
                                <li key={`${option.key}-${gap.assignment_id}`} className="rounded-md border border-red-200 bg-red-50 p-2 text-xs text-red-800">
                                  <p className="font-medium">
                                    {gap.course_code} Group {gap.group_label} ({gap.hours} h)
                                  </p>
                                  <p>{gap.message}</p>
                                  {gap.gap_options && gap.gap_options.length > 0 && (
                                    <p className="mt-1">Options: {gap.gap_options.join(", ")}.</p>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {!approvedLocked && (
                <div className="rounded-xl border border-slate-200 bg-white p-4">
                  <h2 className="text-base font-semibold text-slate-900">Add a course group</h2>
                  <p className="mt-1 text-xs text-slate-500">
                    Use this for a new course or a new laboratory group. It goes into your department.
                  </p>
                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Course</span>
                      <select className="input mt-1" value={newCourse} onChange={(e) => setNewCourse(e.target.value)}>
                        <option value="">Choose a course</option>
                        {board.courses.map((c) => (
                          <option key={c.course_id} value={c.course_id}>
                            {c.code} {c.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Section (optional)</span>
                      <select className="input mt-1" value={newSection} onChange={(e) => setNewSection(e.target.value)}>
                        <option value="">No section</option>
                        {board.sections.map((s) => (
                          <option key={s.section_id} value={s.section_id}>
                            {s.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Group label</span>
                      <input
                        className="input mt-1"
                        value={newLabel}
                        onChange={(e) => setNewLabel(e.target.value)}
                        placeholder="B1"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Hours (empty = course hours)</span>
                      <input
                        className="input mt-1"
                        type="number"
                        min={1}
                        max={20}
                        value={newHours}
                        onChange={(e) => setNewHours(e.target.value)}
                        placeholder="2"
                      />
                    </label>
                  </div>
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => void addGroup()}
                    className="mt-3 rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                  >
                    Add group
                  </button>
                </div>
              )}

              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <h2 className="text-base font-semibold text-slate-900">Load exceptions</h2>
                {board.exceptions.length === 0 ? (
                  <p className="mt-2 text-sm text-slate-600">No load exception for this term.</p>
                ) : (
                  <ul className="mt-2 space-y-2">
                    {board.exceptions.map((item: LoadException) => {
                      const badge = exceptionBadge(item);
                      return (
                        <li key={item.id} className="rounded-lg border border-slate-200 p-3 text-sm">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="font-medium text-slate-900">
                              {item.teacher_name} · +{item.extra_hours} h until {shortDate(item.ends_on)}
                            </p>
                            <span className={`rounded-full border px-2 py-0.5 text-xs ${badge.tone}`}>{badge.label}</span>
                          </div>
                          <p className="mt-1 break-words text-xs text-slate-600">Reason: {item.reason}</p>
                          {item.status === "pending" && !approvedLocked && (
                            <div className="mt-2 flex flex-wrap gap-2">
                              <button
                                type="button"
                                disabled={busy !== null}
                                onClick={() => void decideException(item.id, "approve")}
                                className="rounded-md bg-slate-900 px-3 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60"
                              >
                                Approve exception
                              </button>
                              <button
                                type="button"
                                disabled={busy !== null}
                                onClick={() => void decideException(item.id, "reject")}
                                className="rounded-md border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                              >
                                Reject
                              </button>
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>
          </div>

          <p className="text-xs text-slate-500">
            This page shows load, not performance. There is no teacher ranking and no student feedback.
          </p>
        </>
      )}
    </section>
  );
}
