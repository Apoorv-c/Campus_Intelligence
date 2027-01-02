"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, Session } from "../../../lib/api";
import { roleName } from "../../../lib/roles";

const CARDS = [
  {
    href: "/overview",
    title: "Registrar overview",
    text: "Pipeline counts by stage, the Stuck list with age and owner, pending approvals and a direct approve button for simple items.",
    permission: "reports.read",
  },
  {
    href: "/reports",
    title: "Reports",
    text: "Admissions funnel and fee collection, overall and by programme, with CSV export.",
    permission: "reports.read",
  },
  {
    href: "/admissions",
    title: "Admissions Desk",
    text: "Enquiry to enrolled: checklist, document check, eligibility, recommend, registrar offer with seat hold, fee plan and free seats.",
    permission: "admissions.read",
  },
  {
    href: "/admissions/rules",
    title: "Eligibility rules",
    text: "Approved rules for each programme, with a source and an effective date.",
    permission: "admissions.read",
  },
  {
    href: "/finance",
    title: "Campus Finance",
    text: "Bank statement import with total check, match score with reasons, match, split or not a fee, receipts and reversals.",
    permission: "finance.read",
  },
  {
    href: "/finance/ledger",
    title: "Student ledger",
    text: "Fee plan, instalments, payments, credit balance, waivers and refunds, with a running balance.",
    permission: "finance.read",
  },
  {
    href: "/finance/approvals",
    title: "Finance approvals",
    text: "Refunds and waivers for the finance head. Two people are needed; self approval returns 403.",
    permission: "finance.read",
  },
  {
    href: "/faculty",
    title: "Faculty workload",
    text: "Department workload board: qualifications, weekly limit, other duties, unavailability, open groups, two allocation options and load exceptions.",
    permission: "faculty.read",
  },
  {
    href: "/faculty/me",
    title: "My workload",
    text: "Your own teaching hours, other duties, remaining hours and qualifications for the term.",
    permission: "workload.read_own",
  },
  {
    href: "/timetable",
    title: "TimeTable AI",
    text: "Timetable versions, grid with red edge for conflicts, repair with split group proposal, lock, compare, submit, approve and publish.",
    permission: "timetable.read",
  },
  {
    href: "/timetable",
    title: "Timetable approvals",
    text: "Approve a submitted version and publish it. Only the registrar publishes.",
    permission: "timetable.approve",
  },
  {
    href: "/timetable/me",
    title: "My timetable",
    text: "Your meetings from the published timetable, with ICS and PDF download.",
    permission: "timetable.read_own",
  },
  {
    href: "/parentconnect",
    title: "ParentConnect",
    text: "Guardian links, consent, notice preview with counts and reasons, quiet hours, weekly summary, approvals, delivery status and guardian replies.",
    permission: "admissions.write",
  },
  {
    href: "/portal",
    title: "Parent portal",
    text: "Your child's fees, Pay instalment steps, receipts, timetable, messages, reply to the office and change what you receive.",
    permission: "portal.read_own",
  },
  {
    href: "/ai",
    title: "AI helpers",
    text: "Document Reader, Notice Writer and Reply Sorter. They suggest only, and you can type the values by hand.",
    permission: "ai.use",
  },
  {
    href: "/admin/users",
    title: "Users",
    text: "Invite staff, set the role and the end date. An administrator cannot change their own role.",
    permission: "admin.users",
  },
  {
    href: "/admin/masters",
    title: "Masters",
    text: "Programmes, intakes, sections, rooms, teachers, courses and fee structures. Add by form or CSV.",
    permission: "masters.read",
  },
  {
    href: "/admin/audit",
    title: "Audit history",
    text: "Who did what and when. The log takes inserts only.",
    permission: "audit.read",
  },
];

export default function DashboardPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Session>("/auth/me")
      .then(setSession)
      .catch(() => setError("Cannot load your session."));
  }, []);

  if (error) {
    return (
      <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
        {error}
      </p>
    );
  }
  if (!session) return <p className="text-sm text-slate-600">Loading...</p>;

  const cards = CARDS.filter((card) => session.permissions.includes(card.permission));

  return (
    <section className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">Welcome, {session.user.full_name}</h1>
        <p className="mt-1 text-sm text-slate-600">
          You are signed in as {roleName(session.user.role)} at {session.organization.name}.
        </p>
      </header>

      {cards.length === 0 ? (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          Your role has no screens yet. Later checkpoints add the TimeTable studio,
          ParentConnect, policies, placement and reports.
        </p>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {cards.map((card) => (
            <Link
              key={card.href}
              href={card.href}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-slate-300 hover:shadow"
            >
              <h2 className="text-base font-semibold text-slate-900">{card.title}</h2>
              <p className="mt-1 text-sm text-slate-600">{card.text}</p>
            </Link>
          ))}
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-600">
        <h2 className="text-base font-semibold text-slate-900">What your role can do</h2>
        <ul className="mt-2 flex flex-wrap gap-2">
          {session.permissions.map((permission) => (
            <li key={permission} className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
              {permission}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
