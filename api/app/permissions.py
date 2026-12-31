"""Deny-by-default permission matrix (PRD Section 4).

A role can do only what is listed here. Unknown roles and unknown
permissions are denied. Notes from Section 4:
- Accounts Officer can import statements; Finance Head approves and cannot import.
- Accounts Officer and Finance Head cannot open student documents.
- Registrar cannot enter payments.
- Campus Administrator (and System Administrator) cannot see payments or documents.
- Public applicant has no login. The public form uses the applicant entry only.
"""

ROLES: dict[str, str] = {
    "admissions_officer": "Admissions Officer",
    "registrar": "Registrar",
    "accounts_officer": "Accounts Officer",
    "finance_head": "Finance Head",
    "timetable_coordinator": "TimeTable Coordinator",
    "head_of_department": "Head of Department",
    "teacher": "Teacher",
    "campus_administrator": "Campus Administrator",
    "placement_officer": "Placement Officer",
    "student": "Student",
    "guardian": "Guardian",
    "system_administrator": "System Administrator",
    "applicant": "Public Applicant",
}

PERMISSIONS: dict[str, set[str]] = {
    "admissions_officer": {
        "admissions.read",
        "admissions.write",
        "ai.use",
        "application.recommend",
        "document.read",
        "document.verify",
        "masters.read",
    },
    "registrar": {
        "admissions.read",
        "admissions.rules",
        "ai.use",
        "application.approve",
        "document.read",
        "masters.read",
        "reports.read",
        "students.read",
        "timetable.approve",
        "timetable.publish",
    },
    "accounts_officer": {
        "finance.read",
        "finance.import",
        "finance.allocate",
        "finance.receipt",
        "masters.read",
        "reports.read",
    },
    "finance_head": {
        "finance.read",
        "finance.approve_refund",
        "finance.approve_waiver",
        "masters.read",
        "reports.read",
    },
    "timetable_coordinator": {
        "timetable.read",
        "timetable.edit",
        "timetable.generate",
        "timetable.submit",
        "masters.read",
    },
    "head_of_department": {
        "faculty.read",
        "faculty.assign",
        "timetable.read",
        "reports.read",
    },
    "teacher": {
        "timetable.read_own",
        "workload.read_own",
    },
    "campus_administrator": {
        "campus.read",
        "campus.write",
        "masters.read",
    },
    "placement_officer": {
        "placement.read",
        "placement.write",
    },
    "student": {
        "portal.read_own",
        "finance.pay_own",
    },
    "guardian": {
        "portal.read_own",
        "messages.consent_own",
    },
    "system_administrator": {
        "admin.users",
        "admin.organization",
        "admin.roles",
        "audit.read",
        "masters.read",
        "masters.write",
    },
    "applicant": {
        "public.apply",
    },
}


def permissions_for(role_code: str) -> list[str]:
    return sorted(PERMISSIONS.get(role_code, set()))


def has_permission(role_code: str, permission: str) -> bool:
    return permission in PERMISSIONS.get(role_code, set())


def matrix() -> list[dict]:
    return [
        {"code": code, "name": name, "permissions": permissions_for(code)}
        for code, name in ROLES.items()
    ]
