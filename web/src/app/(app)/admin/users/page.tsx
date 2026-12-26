"use client";

import { useCallback, useEffect, useState } from "react";

import { api, ApiFailure, Paged, Session } from "../../../../lib/api";
import { LOGIN_ROLES, roleName } from "../../../../lib/roles";

type UserItem = {
  id: string;
  full_name: string;
  email: string;
  role: string;
  role_name: string;
  is_active: boolean;
  start_date: string | null;
  end_date: string | null;
  invite_pending: boolean;
  invite_expires_at: string | null;
  last_login_at: string | null;
  version: number;
};

type InviteReply = {
  item: UserItem;
  invite: { token: string; expires_at: string; accept_url: string };
};

const EMPTY_INVITE = {
  full_name: "",
  email: "",
  role: "teacher",
  start_date: "",
  end_date: "",
};

const EMPTY_EDIT = {
  full_name: "",
  role: "",
  start_date: "",
  end_date: "",
  is_active: true,
};

function statusOf(user: UserItem): { label: string; tone: string } {
  if (user.invite_pending) return { label: "Invited", tone: "bg-amber-100 text-amber-900" };
  if (!user.is_active) return { label: "Inactive", tone: "bg-slate-200 text-slate-700" };
  return { label: "Active", tone: "bg-emerald-100 text-emerald-900" };
}

export default function UsersPage() {
  const [me, setMe] = useState<Session | null>(null);
  const [items, setItems] = useState<UserItem[] | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");

  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteForm, setInviteForm] = useState(EMPTY_INVITE);
  const [inviteError, setInviteError] = useState<ApiFailure | null>(null);
  const [createdInvite, setCreatedInvite] = useState<InviteReply["invite"] & { email: string } | null>(null);

  const [editing, setEditing] = useState<UserItem | null>(null);
  const [editForm, setEditForm] = useState(EMPTY_EDIT);
  const [editError, setEditError] = useState<ApiFailure | null>(null);

  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    api<Session>("/auth/me")
      .then(setMe)
      .catch(() => undefined);
  }, []);

  const load = useCallback(
    async (cursor?: string) => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ page_size: "25" });
        if (status) params.set("status", status);
        if (query.trim()) params.set("q", query.trim());
        if (cursor) params.set("cursor", cursor);
        const data = await api<Paged<UserItem>>(`/users?${params.toString()}`);
        setItems((prev) => (cursor ? [...(prev ?? []), ...data.items] : data.items));
        setNextCursor(data.next_cursor);
      } catch (err) {
        setError(err instanceof ApiFailure ? err.message : "Cannot load users.");
        if (!cursor) setItems([]);
      } finally {
        setLoading(false);
      }
    },
    [status, query],
  );

  useEffect(() => {
    void load();
  }, [load]);

  async function submitInvite(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setInviteError(null);
    try {
      const reply = await api<InviteReply>("/users", {
        method: "POST",
        body: {
          full_name: inviteForm.full_name,
          email: inviteForm.email,
          role: inviteForm.role,
          start_date: inviteForm.start_date || undefined,
          end_date: inviteForm.end_date || undefined,
        },
      });
      setCreatedInvite({ ...reply.invite, email: reply.item.email });
      setInviteForm(EMPTY_INVITE);
      setInviteOpen(false);
      setCopied(false);
      await load();
    } catch (err) {
      setInviteError(err instanceof ApiFailure ? err : new ApiFailure(0, { code: "ERROR", message: "Could not send the invite." }));
    } finally {
      setBusy(false);
    }
  }

  function openEdit(user: UserItem) {
    setEditing(user);
    setEditForm({
      full_name: user.full_name,
      role: user.role,
      start_date: user.start_date ?? "",
      end_date: user.end_date ?? "",
      is_active: user.is_active,
    });
    setEditError(null);
  }

  async function submitEdit(event: React.FormEvent) {
    event.preventDefault();
    if (!editing) return;
    setBusy(true);
    setEditError(null);
    try {
      await api(`/users/${editing.id}`, {
        method: "PATCH",
        version: editing.version,
        body: {
          full_name: editForm.full_name,
          role: editForm.role,
          start_date: editForm.start_date || null,
          end_date: editForm.end_date || null,
          is_active: editForm.is_active,
        },
      });
      setEditing(null);
      await load();
    } catch (err) {
      setEditError(err instanceof ApiFailure ? err : new ApiFailure(0, { code: "ERROR", message: "Could not save the user." }));
    } finally {
      setBusy(false);
    }
  }

  const isSelf = editing !== null && me !== null && editing.id === me.user.id;
  const inviteLink = createdInvite
    ? `${typeof window !== "undefined" ? window.location.origin : ""}${createdInvite.accept_url}`
    : "";

  return (
    <section className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Users</h1>
          <p className="mt-1 text-sm text-slate-600">
            Invite staff, set the role and the end date. You cannot change your own role.
          </p>
        </div>
        <button
          onClick={() => {
            setInviteOpen((open) => !open);
            setEditing(null);
            setInviteError(null);
          }}
          className="self-start rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          {inviteOpen ? "Close" : "Invite a user"}
        </button>
      </header>

      {createdInvite && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
          <p className="font-medium">Invite ready for {createdInvite.email}</p>
          <p className="mt-1 break-all font-mono text-xs">{inviteLink}</p>
          <p className="mt-1 text-xs">
            Send this link to the user. It works once and ends on{" "}
            {new Date(createdInvite.expires_at).toLocaleString()}.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              onClick={() => {
                void navigator.clipboard?.writeText(inviteLink);
                setCopied(true);
              }}
              className="rounded-md border border-emerald-300 bg-white px-3 py-1 text-xs text-emerald-900 hover:bg-emerald-100"
            >
              {copied ? "Copied" : "Copy link"}
            </button>
            <button
              onClick={() => setCreatedInvite(null)}
              className="rounded-md px-3 py-1 text-xs text-emerald-900 underline"
            >
              Hide
            </button>
          </div>
        </div>
      )}

      {inviteOpen && (
        <form onSubmit={submitInvite} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Invite a user</h2>
          <div className="mt-3 grid gap-4 sm:grid-cols-2">
            <Field label="Full name" error={inviteError?.fields.full_name}>
              <input
                required
                value={inviteForm.full_name}
                onChange={(e) => setInviteForm({ ...inviteForm, full_name: e.target.value })}
                className="input"
              />
            </Field>
            <Field label="Email" error={inviteError?.fields.email}>
              <input
                required
                type="email"
                value={inviteForm.email}
                onChange={(e) => setInviteForm({ ...inviteForm, email: e.target.value })}
                className="input"
              />
            </Field>
            <Field label="Role" error={inviteError?.fields.role}>
              <select
                value={inviteForm.role}
                onChange={(e) => setInviteForm({ ...inviteForm, role: e.target.value })}
                className="input"
              >
                {LOGIN_ROLES.map((r) => (
                  <option key={r.code} value={r.code}>
                    {r.name}
                  </option>
                ))}
              </select>
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Start date (optional)" error={inviteError?.fields.start_date}>
                <input
                  type="date"
                  value={inviteForm.start_date}
                  onChange={(e) => setInviteForm({ ...inviteForm, start_date: e.target.value })}
                  className="input"
                />
              </Field>
              <Field label="End date (optional)" error={inviteError?.fields.end_date}>
                <input
                  type="date"
                  value={inviteForm.end_date}
                  onChange={(e) => setInviteForm({ ...inviteForm, end_date: e.target.value })}
                  className="input"
                />
              </Field>
            </div>
          </div>
          {inviteError && (
            <p role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {inviteError.message}
            </p>
          )}
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {busy ? "Saving..." : "Create invite"}
            </button>
            <button
              type="button"
              onClick={() => setInviteOpen(false)}
              className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {editing && (
        <form onSubmit={submitEdit} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Edit {editing.email}</h2>
          <div className="mt-3 grid gap-4 sm:grid-cols-2">
            <Field label="Full name" error={editError?.fields.full_name}>
              <input
                required
                value={editForm.full_name}
                onChange={(e) => setEditForm({ ...editForm, full_name: e.target.value })}
                className="input"
              />
            </Field>
            <Field
              label="Role"
              error={editError?.fields.role}
              hint={isSelf ? "You cannot change your own role." : undefined}
            >
              <select
                value={editForm.role}
                disabled={isSelf}
                onChange={(e) => setEditForm({ ...editForm, role: e.target.value })}
                className="input disabled:bg-slate-100"
              >
                {LOGIN_ROLES.map((r) => (
                  <option key={r.code} value={r.code}>
                    {r.name}
                  </option>
                ))}
              </select>
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Start date" error={editError?.fields.start_date}>
                <input
                  type="date"
                  value={editForm.start_date}
                  onChange={(e) => setEditForm({ ...editForm, start_date: e.target.value })}
                  className="input"
                />
              </Field>
              <Field label="End date" error={editError?.fields.end_date}>
                <input
                  type="date"
                  value={editForm.end_date}
                  onChange={(e) => setEditForm({ ...editForm, end_date: e.target.value })}
                  className="input"
                />
              </Field>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={editForm.is_active}
                disabled={isSelf}
                onChange={(e) => setEditForm({ ...editForm, is_active: e.target.checked })}
                className="h-4 w-4"
              />
              Account is active
            </label>
          </div>
          {isSelf && (
            <p className="mt-2 text-xs text-slate-500">
              You cannot change your own role or deactivate your own account.
            </p>
          )}
          {editError && (
            <p role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              {editError.message}
              {editError.fields.role ? ` ${editError.fields.role}` : ""}
              {editError.fields.is_active ? ` ${editError.fields.is_active}` : ""}
            </p>
          )}
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {busy ? "Saving..." : "Save changes"}
            </button>
            <button
              type="button"
              onClick={() => setEditing(null)}
              className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:flex-row sm:items-end">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setQuery(search);
          }}
          className="flex flex-1 flex-wrap items-end gap-3"
        >
          <label className="min-w-[12rem] flex-1 text-sm">
            <span className="font-medium text-slate-700">Search</span>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Name or email"
              className="input mt-1"
            />
          </label>
          <label className="text-sm">
            <span className="font-medium text-slate-700">Status</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)} className="input mt-1">
              <option value="">All</option>
              <option value="active">Active</option>
              <option value="invited">Invited</option>
              <option value="inactive">Inactive</option>
            </select>
          </label>
          <button
            type="submit"
            className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Apply
          </button>
        </form>
      </div>

      {loading && items === null && <p className="text-sm text-slate-600">Loading users...</p>}

      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}

      {items !== null && items.length === 0 && !loading && !error && (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
          No users match this filter.
        </p>
      )}

      {items !== null && items.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="min-w-[44rem] w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2">Name</th>
                <th className="px-4 py-2">Email</th>
                <th className="px-4 py-2">Role</th>
                <th className="px-4 py-2">Status</th>
                <th className="px-4 py-2">End date</th>
                <th className="px-4 py-2">Last sign-in</th>
                <th className="px-4 py-2"></th>
              </tr>
            </thead>
            <tbody>
              {items.map((user) => {
                const s = statusOf(user);
                return (
                  <tr key={user.id} className="border-t border-slate-100">
                    <td className="px-4 py-2 font-medium text-slate-900">{user.full_name}</td>
                    <td className="px-4 py-2 text-slate-600">{user.email}</td>
                    <td className="px-4 py-2 text-slate-600">{roleName(user.role)}</td>
                    <td className="px-4 py-2">
                      <span className={`rounded-full px-2 py-0.5 text-xs ${s.tone}`}>{s.label}</span>
                    </td>
                    <td className="px-4 py-2 text-slate-600">{user.end_date ?? "—"}</td>
                    <td className="px-4 py-2 text-slate-600">
                      {user.last_login_at ? new Date(user.last_login_at).toLocaleString() : "—"}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <button
                        onClick={() => openEdit(user)}
                        className="rounded-md border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-50"
                      >
                        Edit
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {nextCursor && (
        <button
          onClick={() => void load(nextCursor)}
          disabled={loading}
          className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
        >
          {loading ? "Loading..." : "Load more"}
        </button>
      )}
    </section>
  );
}

function Field({
  label,
  error,
  hint,
  children,
}: {
  label: string;
  error?: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block text-sm">
      <span className="font-medium text-slate-700">{label}</span>
      <div className="mt-1">{children}</div>
      {hint && !error && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
      {error && <span className="mt-1 block text-xs text-red-700">{error}</span>}
    </label>
  );
}
