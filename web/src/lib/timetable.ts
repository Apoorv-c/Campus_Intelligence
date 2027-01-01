"use client";

import { ApiFailure } from "./api";

export type Term = {
  id: string;
  name: string;
  starts_on: string;
  ends_on: string;
  is_active: boolean;
  version: number;
};

export type VersionSummary = {
  id: string;
  term_id: string;
  term_name: string | null;
  version_no: number;
  status: string;
  parent_version_id: string | null;
  conflict_count: number;
  hard_conflicts: number;
  meeting_count: number;
  submitted_by_name: string | null;
  submitted_at: string | null;
  approved_by_name: string | null;
  approved_at: string | null;
  published_by_name: string | null;
  published_at: string | null;
  version: number;
};

export type Slot = {
  id: string;
  day_of_week: number;
  day_name: string;
  period: number;
  start_time: string;
  end_time: string;
  label: string;
};

export type Room = {
  id: string;
  code: string;
  name: string;
  capacity: number;
  kind: string;
  is_active: boolean;
};

export type Section = {
  id: string;
  name: string;
  capacity: number;
  students: number;
  intake_name: string;
  programme_code: string;
  label: string;
};

export type Teacher = {
  id: string;
  name: string;
  employee_code: string;
  weekly_limit_hours: number;
  other_duties_hours: number;
  is_active: boolean;
  department: string | null;
  extra_hours: number;
};

export type Course = {
  id: string;
  code: string;
  name: string;
  weekly_hours: number;
};

export type Conflict = {
  id: string;
  code: string;
  severity: string;
  meeting_ids: string[];
  meeting_id: string | null;
  message: string;
  fix: string;
};

export type Meeting = {
  id: string;
  section_id: string;
  section_name: string;
  section_label: string;
  course_id: string;
  course_code: string;
  course_name: string;
  teacher_id: string;
  teacher_name: string;
  teacher_code: string;
  room_id: string;
  room_code: string;
  room_name: string;
  room_capacity: number;
  room_type: string;
  slot_id: string;
  slot_ids: string[];
  day_of_week: number;
  day_name: string;
  period: number;
  start_time: string;
  end_time: string;
  slot_label: string;
  kind: string;
  room_kind: string;
  duration_hours: number;
  group_label: string | null;
  group: string;
  group_key: string;
  students: number;
  locked: boolean;
  version: number;
  conflict_ids: string[];
  has_conflict: boolean;
};

export type SoftPenalty = {
  total: number;
  breakdown: Record<string, number>;
  rule: string;
};

export type TimetableView = {
  version: VersionSummary;
  term: { id: string; name: string; starts_on: string; ends_on: string } | null;
  meetings: Meeting[];
  conflicts: Conflict[];
  hard_conflicts: number;
  soft: SoftPenalty;
  slots: Slot[];
  rooms: Room[];
  sections: Section[];
  teachers: Teacher[];
  courses: Course[];
  message?: string;
};

export type RepairChange = {
  meeting_id: string | null;
  section_id: string;
  section: string;
  group: string;
  students: number;
  slot: string;
  room: string;
  teacher: string;
  load_after: number;
};

export type RepairResult = {
  job_id: string;
  status: string;
  new_version: VersionSummary;
  hard_conflicts: number;
  changed_meetings: number;
  changes: RepairChange[];
  message: string;
  view: TimetableView;
};

export type MoveOption = {
  room_id: string;
  room_code: string;
  room_name: string;
  slot_id: string;
  slot_ids: string[];
  label: string;
};

export type CompareResult = {
  from: VersionSummary;
  to: VersionSummary;
  added: string[];
  removed: string[];
  changed: string[];
  unchanged: number;
  summary: { added: number; removed: number; changed: number; unchanged: number };
  message: string;
};

export type OwnTimetable = {
  teacher: { teacher_id: string; full_name: string; employee_code: string };
  term: { id: string; name: string; starts_on: string; ends_on: string } | null;
  version: VersionSummary | null;
  meetings: Meeting[];
  slots?: Slot[];
  message: string | null;
};

export function errorText(err: unknown, withFields = true): string {
  if (err instanceof ApiFailure) {
    const values = Object.values(err.fields ?? {});
    if (withFields && values.length > 0) return `${err.message} ${values.join(" ")}`;
    return err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

export function statusName(status: string): string {
  const names: Record<string, string> = {
    draft: "Draft",
    submitted: "Submitted",
    approved: "Approved",
    published: "Published",
    archived: "Archived",
  };
  return names[status] ?? status;
}

export function statusClass(status: string): string {
  if (status === "published") return "bg-emerald-100 text-emerald-800";
  if (status === "approved") return "bg-sky-100 text-sky-800";
  if (status === "submitted") return "bg-amber-100 text-amber-800";
  if (status === "archived") return "bg-slate-100 text-slate-600";
  return "bg-violet-100 text-violet-800";
}

export function kindName(kind: string): string {
  const names: Record<string, string> = { classroom: "Classroom", lab: "Lab", seminar: "Seminar" };
  return names[kind] ?? kind;
}
