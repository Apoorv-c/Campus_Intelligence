"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api, ApiFailure, Session } from "../../lib/api";
import { roleName } from "../../lib/roles";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api<Session>("/auth/me")
      .then((data) => {
        if (live) setSession(data);
      })
      .catch((err) => {
        if (!live) return;
        if (err instanceof ApiFailure && err.status === 401) {
          router.replace("/login");
        } else {
          setError(err instanceof Error ? err.message : "Cannot load your session.");
        }
      });
    return () => {
      live = false;
    };
  }, [router]);

  async function signOut() {
    try {
      await api<void>("/auth/logout", { method: "POST" });
    } catch {
      // The session may already be gone. Go to sign in anyway.
    }
    router.replace("/login");
  }

  if (error) {
    return (
      <main className="mx-auto w-full max-w-2xl px-6 py-12">
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      </main>
    );
  }

  if (!session) {
    return (
      <main className="mx-auto w-full max-w-2xl px-6 py-12">
        <p className="text-sm text-slate-600">Loading your workspace...</p>
      </main>
    );
  }

  const can = (permission: string) => session.permissions.includes(permission);
  const nav = [
    { href: "/dashboard", label: "Home", show: true },
    { href: "/overview", label: "Overview", show: can("reports.read") },
    { href: "/reports", label: "Reports", show: can("reports.read") },
    { href: "/admissions", label: "Admissions", show: can("admissions.read") },
    { href: "/admissions/rules", label: "Eligibility rules", show: can("admissions.read") },
    { href: "/finance", label: "Finance", show: can("finance.read") },
    { href: "/finance/approvals", label: "Finance approvals", show: can("finance.read") },
    { href: "/faculty", label: "Faculty", show: can("faculty.read") },
    { href: "/faculty/me", label: "My workload", show: can("workload.read_own") },
    {
      href: "/timetable",
      label: "Timetable",
      show: can("timetable.read") || can("timetable.approve") || can("timetable.publish"),
    },
    { href: "/timetable/me", label: "My timetable", show: can("timetable.read_own") },
    { href: "/parentconnect", label: "ParentConnect", show: can("admissions.write") },
    { href: "/portal", label: "Parent portal", show: session.user.role === "guardian" && can("portal.read_own") },
    { href: "/ai", label: "AI helpers", show: can("ai.use") },
    { href: "/admin/users", label: "Users", show: can("admin.users") },
    { href: "/admin/masters", label: "Masters", show: can("masters.read") },
    { href: "/admin/audit", label: "Audit history", show: can("audit.read") },
  ].filter((item) => item.show);

  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-slate-900">Campus Intelligence</p>
            <p className="truncate text-xs text-slate-500">{session.organization.name}</p>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
            <span className="text-slate-600">
              {session.user.full_name} · {roleName(session.user.role)}
            </span>
            <button
              onClick={() => void signOut()}
              className="rounded-md border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
            >
              Sign out
            </button>
          </div>
        </div>
        <nav className="mx-auto flex w-full max-w-6xl flex-wrap gap-1 px-4 pb-2 sm:px-6">
          {nav.map((item) => {
            const active =
              item.href === "/faculty"
                ? pathname === "/faculty" || (pathname.startsWith("/faculty/") && !pathname.startsWith("/faculty/me"))
                : item.href === "/timetable"
                  ? pathname === "/timetable" || (pathname.startsWith("/timetable/") && !pathname.startsWith("/timetable/me"))
                  : pathname === item.href || pathname.startsWith(`${item.href}/`);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`rounded-md px-3 py-1.5 text-sm ${
                  active
                    ? "bg-slate-900 text-white"
                    : "text-slate-700 hover:bg-slate-100"
                }`}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">{children}</main>
    </div>
  );
}
