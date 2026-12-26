"use client";

import { useEffect, useState } from "react";

import { api, ApiFailure } from "../../lib/api";

type AcceptReply = { email: string; message: string };

export default function AcceptInvitePage() {
  const [token, setToken] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [done, setDone] = useState<AcceptReply | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setToken(params.get("token") ?? "");
  }, []);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setFieldErrors({});
    setError(null);
    if (password !== confirm) {
      setFieldErrors({ confirm: "The two passwords are not the same." });
      return;
    }
    setBusy(true);
    try {
      const reply = await api<AcceptReply>("/auth/accept-invite", {
        method: "POST",
        body: { token, password },
      });
      setDone(reply);
    } catch (err) {
      if (err instanceof ApiFailure) {
        setError(err.message);
        setFieldErrors(err.fields);
      } else {
        setError("The invite could not be used. Try again.");
      }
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
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">Set your password</h1>
      </header>

      {done ? (
        <section className="space-y-3 rounded-xl border border-emerald-200 bg-emerald-50 p-6 text-sm text-emerald-900">
          <p>{done.message}</p>
          <p>
            Sign in as <span className="font-medium">{done.email}</span>.
          </p>
          <a
            href="/login"
            className="inline-block rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            Go to sign in
          </a>
        </section>
      ) : (
        <form
          onSubmit={submit}
          className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          {!token && (
            <p className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              This page needs an invite link with a token. Open the link from your administrator.
            </p>
          )}
          <label className="block text-sm">
            <span className="font-medium text-slate-700">New password</span>
            <input
              type="password"
              required
              minLength={10}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-base"
            />
            <span className="mt-1 block text-xs text-slate-500">Use at least 10 characters.</span>
            {fieldErrors.password && <span className="text-xs text-red-700">{fieldErrors.password}</span>}
          </label>
          <label className="block text-sm">
            <span className="font-medium text-slate-700">Repeat the password</span>
            <input
              type="password"
              required
              minLength={10}
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-base"
            />
            {fieldErrors.confirm && <span className="text-xs text-red-700">{fieldErrors.confirm}</span>}
          </label>

          {error && (
            <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy || !token}
            className="w-full rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            {busy ? "Saving..." : "Save password"}
          </button>
        </form>
      )}
    </main>
  );
}
