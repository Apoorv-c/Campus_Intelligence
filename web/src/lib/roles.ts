export type RoleOption = { code: string; name: string };

// The 12 roles that can sign in. The public applicant role has no login.
export const LOGIN_ROLES: RoleOption[] = [
  { code: "admissions_officer", name: "Admissions Officer" },
  { code: "registrar", name: "Registrar" },
  { code: "accounts_officer", name: "Accounts Officer" },
  { code: "finance_head", name: "Finance Head" },
  { code: "timetable_coordinator", name: "TimeTable Coordinator" },
  { code: "head_of_department", name: "Head of Department" },
  { code: "teacher", name: "Teacher" },
  { code: "campus_administrator", name: "Campus Administrator" },
  { code: "placement_officer", name: "Placement Officer" },
  { code: "student", name: "Student" },
  { code: "guardian", name: "Guardian" },
  { code: "system_administrator", name: "System Administrator" },
];

export function roleName(code: string | undefined | null): string {
  if (!code) return "—";
  return LOGIN_ROLES.find((r) => r.code === code)?.name ?? code;
}

export function formatPaise(paise: number | string | undefined | null): string {
  const value = Number(paise ?? 0);
  return `₹${(value / 100).toLocaleString("en-IN")}`;
}
