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

export type UnavailableSlot = {
  day: string;
  from: string;
  to: string;
  reason_category: string;
};

export type Qualification = {
  course_id: string;
  code: string;
  name: string;
};

export type TeacherAssignment = {
  assignment_id: string;
  course_id: string;
  course_code: string;
  course_name: string;
  section_id: string | null;
  section_name: string | null;
  group_label: string;
  hours: number;
  status: string;
};

export type LoadException = {
  id: string;
  teacher_id: string;
  teacher_name?: string | null;
  term_id: string | null;
  extra_hours: number;
  reason: string;
  ends_on: string;
  status: string;
  decision_note: string | null;
  decided_at: string | null;
  created_at: string;
  expired: boolean;
  requested_by_name?: string | null;
  decided_by_name?: string | null;
};

export type TeacherLoad = {
  teacher_id: string;
  employee_code: string;
  full_name: string;
  is_active: boolean;
  department: string;
  version: number;
  weekly_limit_hours: number;
  other_duties_hours: number;
  other_duties_note: string | null;
  unavailable: UnavailableSlot[];
  teaching_hours: number;
  total_hours: number;
  allowed_hours: number;
  remaining_hours: number;
  above_limit: boolean;
  over_by_hours: number;
  active_exception: LoadException | null;
  pending_exception: LoadException | null;
  qualified_courses: Qualification[];
  assignments: TeacherAssignment[];
};

export type Candidate = {
  teacher_id: string;
  full_name: string;
  employee_code: string;
  teaching_hours: number;
  other_duties_hours: number;
  total_hours: number;
  allowed_hours: number;
  remaining_hours: number;
  total_after_hours: number;
  remaining_after_hours: number;
  fits: boolean;
  needs_extra_hours: number;
  is_active: boolean;
};

export type OpenGroup = {
  assignment_id: string;
  course_id: string;
  course_code: string;
  course_name: string;
  section_id: string | null;
  section_name: string | null;
  group_label: string;
  hours: number;
  candidates: Candidate[];
  nobody_qualified: boolean;
  none_fits: boolean;
  message: string | null;
  gap_options: string[];
};

export type CourseOption = {
  course_id: string;
  code: string;
  name: string;
  weekly_hours: number;
};

export type SectionOption = {
  section_id: string;
  name: string;
  programme_code: string;
  intake_name: string;
  label: string;
};

export type Board = {
  term: Term;
  department: string;
  hod: string;
  today: string;
  teachers: TeacherLoad[];
  open_groups: OpenGroup[];
  group_count: number;
  open_group_count: number;
  all_groups_assigned: boolean;
  allocation_approved: boolean;
  exceptions: LoadException[];
  courses: CourseOption[];
  sections: SectionOption[];
  gap_options: string[];
  unavailable_reasons: Record<string, string>;
};

export type ProposalLine = {
  assignment_id: string;
  course_id: string;
  course_code: string | null;
  course_name: string;
  section_id: string | null;
  section_name: string | null;
  group_label: string;
  hours: number;
  teacher_id: string;
  teacher_name: string;
  total_after_hours: number;
  remaining_after_hours: number;
  allowed_hours: number;
};

export type ProposalGap = {
  assignment_id: string;
  course_id: string;
  course_code: string | null;
  course_name: string;
  section_id: string | null;
  section_name: string | null;
  group_label: string;
  hours: number;
  reason: string;
  message: string;
  gap_options?: string[];
  closest_teacher_id?: string;
  closest_teacher_name?: string;
  closest_remaining_hours?: number;
};

export type ProposalOption = {
  key: string;
  title: string;
  note: string;
  lines: ProposalLine[];
  unassigned: ProposalGap[];
};

export type Proposal = {
  term_id: string;
  term: Term;
  department: string;
  open_group_count: number;
  options: ProposalOption[];
  gap_options: string[];
};

export type AssignmentResult = {
  assignment: {
    id: string;
    course_code: string;
    course_name: string;
    group_label: string;
    hours: number;
    teacher_id: string | null;
    teacher_name: string | null;
    status: string;
  };
  teacher: {
    teacher_id: string;
    full_name: string;
    teaching_hours: number;
    other_duties_hours: number;
    total_hours: number;
    allowed_hours: number;
    remaining_hours: number;
    above_limit: boolean;
  };
  message: string;
};

export type MyAssignment = {
  assignment_id: string;
  term_id: string;
  course_id: string;
  course_code: string;
  course_name: string;
  section_id: string | null;
  section_name: string | null;
  group_label: string;
  hours: number;
  status: string;
  department: string;
};

export type MyWorkload = {
  teacher: {
    teacher_id: string;
    employee_code: string;
    full_name: string;
    email: string | null;
    is_active: boolean;
    department: string | null;
    weekly_limit_hours: number;
    other_duties_hours: number;
    other_duties_note: string | null;
    unavailable: UnavailableSlot[];
    version: number;
  };
  term: Term | null;
  terms: Term[];
  load: {
    teaching_hours: number;
    other_duties_hours: number;
    total_hours: number;
    weekly_limit_hours: number;
    exception_extra_hours: number;
    allowed_hours: number;
    remaining_hours: number;
    above_limit: boolean;
    over_by_hours: number;
    active_exception: LoadException | null;
  };
  assignments: MyAssignment[];
  exceptions: LoadException[];
  qualifications: { course_id: string; code: string; name: string; approved_at: string | null }[];
  unavailable_reasons: Record<string, string>;
};

export const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export const DEFAULT_REASONS: Record<string, string> = {
  official_duty: "Official duty",
  examination_duty: "Examination duty",
  training: "Training",
  medical: "Medical",
  family: "Family",
  other: "Other",
};

export function reasonLabel(category: string): string {
  return DEFAULT_REASONS[category] ?? category;
}

export function shortDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value.length <= 10 ? `${value}T00:00:00` : value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
}

export function isoPlusDays(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return date.toISOString().slice(0, 10);
}

export function errorText(err: unknown, fallback: string): string {
  if (err instanceof ApiFailure) {
    const details = Object.values(err.fields ?? {}).filter(Boolean);
    if (err.code === "VALIDATION_ERROR" && details.length > 0) {
      return `${err.message} (${details.join("; ")})`;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : fallback;
}

export function groupTitle(group: { course_code: string | null; course_name: string; group_label: string }): string {
  return `${group.course_code ?? ""} ${group.course_name} · Group ${group.group_label}`.trim();
}

export function slotText(slot: UnavailableSlot): string {
  return `${slot.day} ${slot.from} to ${slot.to} · ${reasonLabel(slot.reason_category)}`;
}

export function exceptionBadge(item: LoadException): { label: string; tone: string } {
  if (item.status === "approved" && !item.expired) {
    return { label: "Active", tone: "border-emerald-200 bg-emerald-50 text-emerald-800" };
  }
  if (item.status === "approved" && item.expired) {
    return { label: "Ended – above limit again", tone: "border-red-200 bg-red-50 text-red-800" };
  }
  if (item.status === "rejected") {
    return { label: "Rejected", tone: "border-slate-200 bg-slate-100 text-slate-700" };
  }
  return { label: "Pending", tone: "border-amber-200 bg-amber-50 text-amber-800" };
}
