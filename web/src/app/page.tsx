"use client";

import { useEffect, useState } from "react";

type Health = {
  status: string;
  service: string;
  version: string;
  environment: string;
  database: { server?: string; extensions?: string[]; error?: string } | string;
};

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export default function Home() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/api/v1/health`);
      if (!res.ok) throw new Error(`API returned ${res.status}`);
      setHealth((await res.json()) as Health);
    } catch (e) {
      setHealth(null);
      setError(e instanceof Error ? e.message : "Cannot reach the API");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const db = health && typeof health.database !== "string" ? health.database : null;

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-3xl flex-col gap-8 px-6 py-12">
      <header>
        <p className="text-sm font-medium uppercase tracking-wide text-slate-500">
          AI Mill · Institutional Intelligence
        </p>
        <h1 className="mt-2 text-3xl font-semibold text-slate-900">Campus Intelligence</h1>
        <p className="mt-2 text-slate-600">
          One student record that admissions, timetable, fees, faculty and placement can all trust.
        </p>
      </header>

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-medium text-slate-900">Setup status</h2>
          <button
            onClick={() => void load()}
            className="rounded-md border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
          >
            Check again
          </button>
        </div>

        {loading && <p className="mt-4 text-sm text-slate-600">Checking the API...</p>}

        {!loading && error && (
          <div className="mt-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            API not reachable at {API_URL}: {error}
          </div>
        )}

        {!loading && health && (
          <div className="mt-4 space-y-3 text-sm">
            <Row
              label="API"
              value={health.status === "ok" ? "Running" : "Running, database problem"}
              ok={health.status === "ok"}
            />
            <Row label="Service" value={`${health.service} v${health.version}`} ok />
            <Row label="Environment" value={health.environment} ok />
            {db ? (
              <>
                <Row
                  label="PostgreSQL"
                  value={db.server ? `Connected (${db.server})` : "Not connected"}
                  ok={Boolean(db.server)}
                />
                <Row
                  label="Extensions"
                  value={(db.extensions ?? []).join(", ") || "None"}
                  ok={Boolean(db.extensions?.includes("vector"))}
                />
              </>
            ) : (
              <Row label="PostgreSQL" value="Not connected" ok={false} />
            )}
          </div>
        )}
      </section>

      <footer className="space-y-1 text-xs text-slate-500">
        <p>
          <a className="font-medium text-slate-700 underline" href="/login">
            Sign in to the admin screens
          </a>
        </p>
        <p>
          API docs at{" "}
          <a className="underline" href={`${API_URL}/docs`}>
            {API_URL}/docs
          </a>
        </p>
      </footer>
    </main>
  );
}

function Row({ label, value, ok }: { label: string; value: string; ok: boolean }) {
  return (
    <div className="flex items-center justify-between gap-4 border-b border-slate-100 pb-2 last:border-0 last:pb-0">
      <span className="text-slate-500">{label}</span>
      <span className="flex items-center gap-2 font-medium text-slate-900">
        <span
          className={`inline-block h-2 w-2 rounded-full ${ok ? "bg-emerald-500" : "bg-red-500"}`}
        />
        {value}
      </span>
    </div>
  );
}
