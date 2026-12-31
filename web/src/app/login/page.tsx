"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { api, ApiFailure, Session } from "../../lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api<Session>("/auth/login", { method: "POST", body: { email, password } });
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof ApiFailure ? err.message : "Sign in failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-md flex-col justify-center gap-6 px-6 py-12">
      <header>
        <p className="text-sm font-medium uppercase tracking-wide text-slate-500">
          Campus Intelligence
        </p>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">Sign in</h1>
      </header>

      <form
        onSubmit={submit}
        className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Email</span>
          <input
            type="email"
            required
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-base"
            placeholder="name@mit.edu.in"
          />
        </label>
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Password</span>
          <input
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-base"
          />
        </label>

        {error && (
          <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy}
          className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
        >
          {busy ? "Signing in..." : "Sign in"}
        </button>
        <p className="text-xs text-slate-500">
          Demo users use the password Campus@123. Ask the System Administrator for an invite if you
          have no account.
        </p>
      </form>

      <p className="text-center text-xs text-slate-500">
        New applicant?{" "}
        <a className="underline" href="/enquiry">
          Open the enquiry form
        </a>
      </p>

      <p className="text-center text-xs text-slate-500">
        <a className="underline" href="/">
          Back to setup status
        </a>
      </p>
    </main>
  );
}
