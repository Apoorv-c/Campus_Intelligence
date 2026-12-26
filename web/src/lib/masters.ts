export type FieldType = "text" | "number" | "date" | "select" | "checkbox" | "ref" | "instalments";

export type FieldDef = {
  key: string;
  label: string;
  type: FieldType;
  required?: boolean;
  options?: { value: string; label: string }[];
  refKind?: "programmes" | "intakes";
  hint?: string;
  defaultValue?: string | boolean;
};

export type ColumnDef = {
  key: string;
  label: string;
  type?: "bool" | "ref" | "rupees" | "instalments" | "text";
  refKind?: "programmes" | "intakes";
};

export type KindDef = {
  key: string;
  title: string;
  singular: string;
  fields: FieldDef[];
  columns: ColumnDef[];
  csv: string;
  csvExample: string;
};

const ACTIVE_FIELD: FieldDef = {
  key: "is_active",
  label: "Active",
  type: "checkbox",
  defaultValue: true,
};

const ACTIVE_COLUMN: ColumnDef = { key: "is_active", label: "Active", type: "bool" };
const VERSION_COLUMN: ColumnDef = { key: "version", label: "Version" };

export const KINDS: KindDef[] = [
  {
    key: "programmes",
    title: "Programmes",
    singular: "programme",
    fields: [
      { key: "code", label: "Code", type: "text", required: true, hint: "For example BCA" },
      { key: "name", label: "Name", type: "text", required: true },
      { key: "level", label: "Level", type: "text", hint: "For example Undergraduate" },
      { key: "duration_years", label: "Years", type: "number" },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "code", label: "Code" },
      { key: "name", label: "Name" },
      { key: "level", label: "Level" },
      { key: "duration_years", label: "Years" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "code,name,level,duration_years,is_active",
    csvExample: "BCA,Bachelor of Computer Applications,Undergraduate,3,true",
  },
  {
    key: "intakes",
    title: "Intakes",
    singular: "intake",
    fields: [
      { key: "programme_id", label: "Programme", type: "ref", refKind: "programmes", required: true },
      { key: "name", label: "Name", type: "text", required: true, hint: "For example 2026-27 Odd Semester" },
      { key: "academic_year", label: "Academic year", type: "text", required: true, hint: "2026-27" },
      { key: "starts_on", label: "Starts on", type: "date" },
      { key: "ends_on", label: "Ends on", type: "date" },
      { key: "capacity", label: "Seats", type: "number", required: true },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "programme_id", label: "Programme", type: "ref", refKind: "programmes" },
      { key: "name", label: "Name" },
      { key: "academic_year", label: "Year" },
      { key: "starts_on", label: "Starts" },
      { key: "ends_on", label: "Ends" },
      { key: "capacity", label: "Seats" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "programme_code,name,academic_year,starts_on,ends_on,capacity,is_active",
    csvExample: "BCA,2026-27 Odd Semester,2026-27,2026-07-01,2026-12-20,60,true",
  },
  {
    key: "sections",
    title: "Sections",
    singular: "section",
    fields: [
      { key: "intake_id", label: "Intake", type: "ref", refKind: "intakes", required: true },
      { key: "name", label: "Name", type: "text", required: true, hint: "For example A" },
      { key: "capacity", label: "Capacity", type: "number", required: true },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "intake_id", label: "Intake", type: "ref", refKind: "intakes" },
      { key: "name", label: "Section" },
      { key: "capacity", label: "Capacity" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "programme_code,intake_name,name,capacity,is_active",
    csvExample: "BCA,2026-27 Odd Semester,A,30,true",
  },
  {
    key: "rooms",
    title: "Rooms",
    singular: "room",
    fields: [
      { key: "code", label: "Code", type: "text", required: true, hint: "For example R-101" },
      { key: "name", label: "Name", type: "text", required: true },
      { key: "capacity", label: "Capacity", type: "number", required: true },
      {
        key: "kind",
        label: "Kind",
        type: "select",
        defaultValue: "classroom",
        options: [
          { value: "classroom", label: "Classroom" },
          { value: "lab", label: "Lab" },
          { value: "seminar", label: "Seminar hall" },
        ],
      },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "code", label: "Code" },
      { key: "name", label: "Name" },
      { key: "capacity", label: "Capacity" },
      { key: "kind", label: "Kind" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "code,name,capacity,kind,is_active",
    csvExample: "R-101,Classroom 101,40,classroom,true",
  },
  {
    key: "teachers",
    title: "Teachers",
    singular: "teacher",
    fields: [
      { key: "employee_code", label: "Employee code", type: "text", required: true },
      { key: "full_name", label: "Full name", type: "text", required: true },
      { key: "email", label: "Email", type: "text" },
      { key: "department", label: "Department", type: "text" },
      { key: "weekly_limit_hours", label: "Weekly limit (hours)", type: "number", defaultValue: "18" },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "employee_code", label: "Code" },
      { key: "full_name", label: "Name" },
      { key: "email", label: "Email" },
      { key: "department", label: "Department" },
      { key: "weekly_limit_hours", label: "Weekly limit" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "employee_code,full_name,email,department,weekly_limit_hours,is_active",
    csvExample: "T001,Dr. Neha Kulkarni,neha.kulkarni@mit.edu.in,Computer Applications,18,true",
  },
  {
    key: "courses",
    title: "Courses",
    singular: "course",
    fields: [
      { key: "programme_id", label: "Programme", type: "ref", refKind: "programmes", required: true },
      { key: "code", label: "Code", type: "text", required: true, hint: "For example BCA-101" },
      { key: "name", label: "Name", type: "text", required: true },
      { key: "semester", label: "Semester", type: "number", required: true },
      { key: "weekly_hours", label: "Weekly hours", type: "number", defaultValue: "4" },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "programme_id", label: "Programme", type: "ref", refKind: "programmes" },
      { key: "code", label: "Code" },
      { key: "name", label: "Name" },
      { key: "semester", label: "Semester" },
      { key: "weekly_hours", label: "Weekly hours" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "programme_code,code,name,semester,weekly_hours,is_active",
    csvExample: "BCA,BCA-101,Programming in C,1,4,true",
  },
  {
    key: "fee-structures",
    title: "Fee structures",
    singular: "fee structure",
    fields: [
      { key: "programme_id", label: "Programme", type: "ref", refKind: "programmes", required: true },
      { key: "intake_id", label: "Intake (optional)", type: "ref", refKind: "intakes" },
      { key: "name", label: "Name", type: "text", required: true },
      { key: "instalments", label: "Instalments", type: "instalments", required: true },
      ACTIVE_FIELD,
    ],
    columns: [
      { key: "programme_id", label: "Programme", type: "ref", refKind: "programmes" },
      { key: "name", label: "Name" },
      { key: "total_paise", label: "Total", type: "rupees" },
      { key: "instalments", label: "Instalments", type: "instalments" },
      ACTIVE_COLUMN,
      VERSION_COLUMN,
    ],
    csv: "programme_code,name,intake_name,instalment_no,label,amount_rupees,due_after_days,is_active",
    csvExample:
      "BCA,BCA Fee Structure 2026-27,2026-27 Odd Semester,1,First instalment,28600,0,true\n" +
      "BCA,BCA Fee Structure 2026-27,2026-27 Odd Semester,2,Second instalment,14300,90,true\n" +
      "BCA,BCA Fee Structure 2026-27,2026-27 Odd Semester,3,Third instalment,14300,180,true",
  },
];
