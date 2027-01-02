"use client";

import { useCallback, useEffect, useState } from "react";

import { api, Session } from "../../../lib/api";
import {
  Conversation,
  Delivery,
  Guardian,
  GuardianTask,
  Notice,
  Preview,
  StudentOption,
  Template,
  Topic,
  deliveryStatusName,
  errorText,
  shortDateTime,
} from "../../../lib/parentconnect";

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
      <div className="mt-3 space-y-3 text-sm text-slate-700">{children}</div>
    </section>
  );
}

function badge(text: string): string {
  const value = text.toLowerCase();
  if (value.includes("sent") && !value.includes("not sent")) return "bg-emerald-100 text-emerald-800";
  if (value.includes("awaiting") || value.includes("scheduled") || value.includes("queued") || value.includes("sending")) return "bg-amber-100 text-amber-800";
  if (value.includes("not sent") || value.includes("skipped") || value.includes("blocked") || value.includes("revoked")) return "bg-red-100 text-red-800";
  if (value.includes("approved") || value.includes("verified") || value.includes("draft")) return "bg-sky-100 text-sky-800";
  return "bg-slate-100 text-slate-700";
}

export default function ParentConnectPage() {
  const [session, setSession] = useState<Session | null>(null);
  const [topics, setTopics] = useState<Topic[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [students, setStudents] = useState<StudentOption[]>([]);
  const [guardians, setGuardians] = useState<Guardian[]>([]);
  const [tasks, setTasks] = useState<GuardianTask[]>([]);
  const [notices, setNotices] = useState<Notice[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [openNotice, setOpenNotice] = useState<{ notice: Notice; deliveries: Delivery[] } | null>(null);

  // Notice form
  const [topic, setTopic] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [urgency, setUrgency] = useState("normal");
  const [audienceKind, setAudienceKind] = useState<"student" | "section">("student");
  const [audienceStudent, setAudienceStudent] = useState("");
  const [audienceSection, setAudienceSection] = useState("");
  const [preview, setPreview] = useState<(Preview & { noticeId: string }) | null>(null);

  // Guardian form
  const [gName, setGName] = useState("");
  const [gMobile, setGMobile] = useState("");
  const [gEmail, setGEmail] = useState("");
  const [linkStudent, setLinkStudent] = useState("");
  const [linkGuardian, setLinkGuardian] = useState("");
  const [blockReason, setBlockReason] = useState("");

  // Template form
  const [tCode, setTCode] = useState("");
  const [tName, setTName] = useState("");
  const [tTopic, setTTopic] = useState("fees");
  const [tTitle, setTTitle] = useState("");
  const [tBody, setTBody] = useState("");

  // Conversation reply
  const [replyText, setReplyText] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      const [t, tpl, st, g, n, c] = await Promise.all([
        api<{ items: Topic[] }>("/parentconnect/topics"),
        api<{ items: Template[] }>("/parentconnect/templates"),
        api<{ items: StudentOption[] }>("/parentconnect/students"),
        api<{ items: Guardian[]; tasks: GuardianTask[] }>("/parentconnect/guardians"),
        api<{ items: Notice[] }>("/parentconnect/notices"),
        api<{ items: Conversation[] }>("/parentconnect/conversations"),
      ]);
      setTopics(t.items);
      setTemplates(tpl.items);
      setStudents(st.items);
      setGuardians(g.items);
      setTasks(g.tasks);
      setNotices(n.items);
      setConversations(c.items);
      setError(null);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    api<Session>("/auth/me").then(setSession).catch(() => undefined);
    void load();
  }, [load]);

  async function act(work: () => Promise<string | void>) {
    setBusy(true);
    setFlash(null);
    setError(null);
    try {
      const message = await work();
      if (message) setFlash(message);
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const sections = Array.from(
    new Map(students.filter((s) => s.section_id).map((s) => [s.section_id as string, `${s.programme_code} · Section ${s.section_name}`])).entries(),
  );
  const approvedTemplates = templates.filter((tpl) => tpl.is_approved && (!topic || tpl.topic === topic));
  const canApprove = Boolean(session?.permissions.includes("application.approve"));

  function audience(): Record<string, string> | null {
    if (audienceKind === "student") return audienceStudent ? { student_ids: audienceStudent } : null;
    return audienceSection ? { section_id: audienceSection } : null;
  }

  async function createAndPreview() {
    const chosenAudience = audience();
    if (!topic || !templateId || !chosenAudience) {
      setError("Choose a topic, an approved template and who receives the notice.");
      return;
    }
    setBusy(true);
    setError(null);
    setFlash(null);
    try {
      const created = await api<{ item: Notice; message: string }>("/parentconnect/notices", {
        method: "POST",
        body: { topic, template_id: templateId, urgency, audience: chosenAudience },
      });
      const result = await api<Preview>(`/parentconnect/notices/${created.item.id}/preview`, { method: "POST" });
      setPreview({ ...result, noticeId: created.item.id });
      setFlash(result.message);
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function sendNotice(noticeId: string) {
    await act(async () => {
      const result = await api<{ message: string; status: string }>(`/parentconnect/notices/${noticeId}/send`, { method: "POST" });
      setPreview(null);
      return result.message;
    });
  }

  async function showNotice(noticeId: string) {
    try {
      const detail = await api<{ item: Notice; deliveries: Delivery[] }>(`/parentconnect/notices/${noticeId}`);
      setOpenNotice({ notice: detail.item, deliveries: detail.deliveries });
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">ParentConnect</h1>
        <p className="mt-1 text-sm text-slate-600">
          Guardian links, consent, notice preview with counts and reasons, quiet hours, weekly limit, approvals,
          delivery status and guardian replies.
        </p>
      </header>

      {error ? (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      ) : null}
      {!loaded && !error ? <p className="text-sm text-slate-600">Loading ParentConnect...</p> : null}
      {flash ? (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          {flash}
        </p>
      ) : null}

      <div className="grid gap-5 lg:grid-cols-2">
        <Panel title="New notice (preview first)">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="text-slate-600">Topic</span>
              <select
                value={topic}
                onChange={(event) => {
                  setTopic(event.target.value);
                  setTemplateId("");
                }}
                className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1.5"
              >
                <option value="">Choose a topic</option>
                {topics.map((item) => (
                  <option key={item.code} value={item.code}>
                    {item.name}
                    {item.legal_duty ? " (legal duty)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-slate-600">Approved template</span>
              <select value={templateId} onChange={(event) => setTemplateId(event.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1.5">
                <option value="">Choose a template</option>
                {approvedTemplates.map((tpl) => (
                  <option key={tpl.id} value={tpl.id}>
                    {tpl.code} v{tpl.version_no} · {tpl.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-slate-600">Urgency</span>
              <select value={urgency} onChange={(event) => setUrgency(event.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1.5">
                <option value="normal">Normal</option>
                <option value="urgent">Urgent (needs a second person)</option>
              </select>
            </label>
            <label className="block">
              <span className="text-slate-600">Send to</span>
              <select value={audienceKind} onChange={(event) => setAudienceKind(event.target.value as "student" | "section")} className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1.5">
                <option value="student">One student</option>
                <option value="section">One section</option>
              </select>
            </label>
            {audienceKind === "student" ? (
              <label className="block sm:col-span-2">
                <span className="text-slate-600">Student</span>
                <select value={audienceStudent} onChange={(event) => setAudienceStudent(event.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1.5">
                  <option value="">Choose a student</option>
                  {students.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.full_name} · {item.student_no}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <label className="block sm:col-span-2">
                <span className="text-slate-600">Section</span>
                <select value={audienceSection} onChange={(event) => setAudienceSection(event.target.value)} className="mt-1 w-full rounded-md border border-slate-300 px-2 py-1.5">
                  <option value="">Choose a section</option>
                  {sections.map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => void createAndPreview()}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Save draft and preview
          </button>

          {preview ? (
            <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3">
              <p className="text-base font-semibold text-slate-900">
                {preview.to_send} to send · {preview.not_sent} not sent · {preview.students_portal} students see it in the portal
              </p>
              {Object.keys(preview.counts.reasons).length > 0 ? (
                <p>
                  Reasons:{" "}
                  {Object.entries(preview.counts.reasons)
                    .map(([reason, count]) => `${count} ${reason.replace(/_/g, " ")}`)
                    .join(", ")}
                </p>
              ) : null}
              {preview.not_sent_list.length > 0 ? (
                <ul className="list-disc pl-5">
                  {preview.not_sent_list.slice(0, 8).map((item, index) => (
                    <li key={`${item.student_name}-${index}`}>
                      {item.student_name}
                      {item.guardian_name ? ` (${item.guardian_name})` : ""}: {item.reason_text}
                    </li>
                  ))}
                </ul>
              ) : null}
              {preview.samples.map((sample, index) => (
                <div key={index} className="rounded bg-white p-2">
                  <p className="font-medium text-slate-900">{sample.title}</p>
                  <p>{sample.text}</p>
                  <p className="text-xs text-slate-500">Channels: {sample.channels.join(", ")}</p>
                </div>
              ))}
              {preview.needs_approval ? (
                <p className="rounded-md border border-amber-200 bg-amber-50 p-2 text-amber-900">
                  Needs approval: {preview.approval_reasons.join("; ")}
                </p>
              ) : null}
              <button
                type="button"
                disabled={busy}
                onClick={() => void sendNotice(preview.noticeId)}
                className="rounded-md bg-blue-600 px-3 py-1.5 text-sm text-white hover:bg-blue-700 disabled:opacity-50"
              >
                Send notice
              </button>
            </div>
          ) : null}
        </Panel>

        <Panel title="Notices">
          {notices.length === 0 ? (
            <p className="text-slate-600">No notices yet.</p>
          ) : (
            <ul className="space-y-2">
              {notices.map((notice) => (
                <li key={notice.id} className="rounded-md border border-slate-200 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="font-medium text-slate-900">{notice.title}</p>
                      <p className="text-xs text-slate-500">
                        {notice.topic} · {notice.urgency} · {shortDateTime(notice.created_at)}
                        {notice.scheduled_for ? ` · scheduled ${shortDateTime(notice.scheduled_for)}` : ""}
                      </p>
                    </div>
                    <span className={`rounded-full px-2 py-0.5 text-xs ${badge(notice.status)}`}>{notice.status.replace(/_/g, " ")}</span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button type="button" onClick={() => void showNotice(notice.id)} className="rounded-md border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50">
                      Deliveries
                    </button>
                    {notice.status === "draft" ? (
                      <button type="button" disabled={busy} onClick={() => void sendNotice(notice.id)} className="rounded-md border border-blue-300 px-2 py-1 text-xs text-blue-800 hover:bg-blue-50">
                        Send
                      </button>
                    ) : null}
                    {notice.status === "awaiting_approval" && canApprove ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void act(async () => {
                            const result = await api<{ message: string }>(`/parentconnect/notices/${notice.id}/approve`, { method: "POST" });
                            return result.message;
                          })
                        }
                        className="rounded-md bg-emerald-600 px-2 py-1 text-xs text-white hover:bg-emerald-700"
                      >
                        Approve and send
                      </button>
                    ) : null}
                    {notice.status === "awaiting_approval" && !canApprove ? (
                      <span className="text-xs text-amber-800">Waiting for the registrar</span>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
          <a href="/api/v1/parentconnect/notices.csv" className="inline-block text-xs text-blue-700 underline">
            Delivery report (CSV, masked contacts)
          </a>
          {openNotice ? (
            <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3">
              <div className="flex items-center justify-between">
                <p className="font-semibold text-slate-900">Deliveries: {openNotice.notice.title}</p>
                <button type="button" onClick={() => setOpenNotice(null)} className="text-xs text-slate-500 underline">
                  Close
                </button>
              </div>
              <div className="max-h-64 overflow-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="text-slate-500">
                      <th className="py-1">Student</th>
                      <th>Guardian</th>
                      <th>Channel</th>
                      <th>Contact</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {openNotice.deliveries.map((d) => (
                      <tr key={d.id} className="border-t border-slate-200">
                        <td className="py-1">{d.student_name}</td>
                        <td>{d.guardian_name ?? "Student portal"}</td>
                        <td>{d.channel}</td>
                        <td>{d.contact_masked || "-"}</td>
                        <td title={d.reason ?? ""}>{deliveryStatusName(d.status)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}
        </Panel>

        <Panel title="Guardian replies">
          {conversations.length === 0 ? (
            <p className="text-slate-600">No replies from guardians yet.</p>
          ) : (
            <ul className="space-y-3">
              {conversations.map((conv) => (
                <li key={conv.id} className="rounded-md border border-slate-200 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-medium text-slate-900">
                      {conv.guardian_name} · {conv.student_name}
                    </p>
                    <span className={`rounded-full px-2 py-0.5 text-xs ${badge(conv.status)}`}>{conv.status}</span>
                  </div>
                  <p className="text-xs text-slate-500">
                    Office: {conv.office} · due {shortDateTime(conv.due_at)}
                    {conv.overdue ? " (late)" : ""}
                  </p>
                  {(conv.messages ?? []).map((msg) => (
                    <p key={msg.id} className={`mt-1 text-xs ${msg.sender === "guardian" ? "text-slate-700" : "text-blue-900"}`}>
                      <strong>{msg.sender === "guardian" ? "Guardian" : "Office"}:</strong> {msg.body}
                    </p>
                  ))}
                  {conv.status !== "closed" ? (
                    <>
                      <textarea
                        rows={2}
                        value={replyText[conv.id] ?? ""}
                        onChange={(event) => setReplyText({ ...replyText, [conv.id]: event.target.value })}
                        maxLength={1000}
                        placeholder="Write an answer"
                        className="mt-2 w-full rounded-md border border-slate-300 p-2 text-sm"
                      />
                      <div className="mt-1 flex gap-2">
                        <button
                          type="button"
                          disabled={busy || !(replyText[conv.id] ?? "").trim()}
                          onClick={() =>
                            void act(async () => {
                              const result = await api<{ message: string }>(`/parentconnect/conversations/${conv.id}/reply`, {
                                method: "POST",
                                body: { body: replyText[conv.id] },
                              });
                              setReplyText({ ...replyText, [conv.id]: "" });
                              return result.message;
                            })
                          }
                          className="rounded-md bg-slate-900 px-2 py-1 text-xs text-white disabled:opacity-50"
                        >
                          Reply
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void act(async () => {
                              const result = await api<{ message: string }>(`/parentconnect/conversations/${conv.id}/close`, { method: "POST" });
                              return result.message;
                            })
                          }
                          className="rounded-md border border-slate-300 px-2 py-1 text-xs hover:bg-slate-50"
                        >
                          Close
                        </button>
                      </div>
                    </>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Guardians and links">
          <div className="grid gap-2 sm:grid-cols-3">
            <input value={gName} onChange={(event) => setGName(event.target.value)} placeholder="Guardian name" className="rounded-md border border-slate-300 px-2 py-1.5" />
            <input value={gMobile} onChange={(event) => setGMobile(event.target.value)} placeholder="Mobile" className="rounded-md border border-slate-300 px-2 py-1.5" />
            <input value={gEmail} onChange={(event) => setGEmail(event.target.value)} placeholder="Email (optional)" className="rounded-md border border-slate-300 px-2 py-1.5" />
          </div>
          <button
            type="button"
            disabled={busy || !gName.trim() || !gMobile.trim()}
            onClick={() =>
              void act(async () => {
                const result = await api<{ message: string }>("/parentconnect/guardians", {
                  method: "POST",
                  body: { full_name: gName, mobile: gMobile, email: gEmail || undefined },
                });
                setGName("");
                setGMobile("");
                setGEmail("");
                return result.message;
              })
            }
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50"
          >
            Add guardian
          </button>

          <div className="grid gap-2 sm:grid-cols-2">
            <select value={linkStudent} onChange={(event) => setLinkStudent(event.target.value)} className="rounded-md border border-slate-300 px-2 py-1.5">
              <option value="">Choose a student</option>
              {students.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.full_name} · {item.student_no}
                </option>
              ))}
            </select>
            <select value={linkGuardian} onChange={(event) => setLinkGuardian(event.target.value)} className="rounded-md border border-slate-300 px-2 py-1.5">
              <option value="">Choose a guardian</option>
              {guardians.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.full_name} · {g.mobile_masked}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            disabled={busy || !linkStudent || !linkGuardian}
            onClick={() =>
              void act(async () => {
                const result = await api<{ message: string }>("/parentconnect/links", {
                  method: "POST",
                  body: { student_id: linkStudent, guardian_id: linkGuardian },
                });
                return result.message;
              })
            }
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50"
          >
            Add link (verify it next)
          </button>

          {tasks.length > 0 ? (
            <div className="rounded-md border border-amber-200 bg-amber-50 p-2">
              <p className="font-medium text-amber-900">Open tasks ({tasks.length})</p>
              {tasks.map((task) => (
                <div key={task.id} className="mt-1 flex items-center justify-between gap-2 text-xs">
                  <span>
                    {task.kind.replace(/_/g, " ")}: {task.note}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void act(async () => {
                        const result = await api<{ message: string }>(`/parentconnect/tasks/${task.id}/done`, { method: "POST" });
                        return result.message;
                      })
                    }
                    className="rounded-md border border-slate-300 bg-white px-2 py-0.5"
                  >
                    Mark done
                  </button>
                </div>
              ))}
            </div>
          ) : null}

          <ul className="space-y-2">
            {guardians.length === 0 ? (
              <li className="text-slate-600">No guardian yet. Add one with the form above.</li>
            ) : null}
            {guardians.map((g) => (
              <li key={g.id} className="rounded-md border border-slate-200 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-medium text-slate-900">
                      {g.full_name} <span className={`ml-1 rounded-full px-2 py-0.5 text-xs ${badge(g.status)}`}>{g.status}</span>
                    </p>
                    <p className="text-xs text-slate-500">
                      {g.mobile_masked} · {g.email_masked} · {g.preferred_language}
                      {g.user_id ? " · portal login" : ""}
                    </p>
                  </div>
                  {g.status !== "blocked" ? (
                    <div className="flex items-center gap-1">
                      <input
                        value={blockReason}
                        onChange={(event) => setBlockReason(event.target.value)}
                        placeholder="Wrong number"
                        className="w-32 rounded-md border border-slate-300 px-2 py-1 text-xs"
                      />
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void act(async () => {
                            const result = await api<{ message: string }>(`/parentconnect/guardians/${g.id}/block`, {
                              method: "POST",
                              body: { reason: blockReason || "Wrong number reported" },
                            });
                            setBlockReason("");
                            return result.message;
                          })
                        }
                        className="rounded-md border border-red-300 px-2 py-1 text-xs text-red-700 hover:bg-red-50"
                      >
                        Block (wrong number)
                      </button>
                    </div>
                  ) : null}
                </div>
                {g.links.length === 0 ? (
                  <p className="mt-1 text-xs text-slate-500">No links.</p>
                ) : (
                  g.links.map((link) => (
                    <div key={link.id} className="mt-2 rounded bg-slate-50 p-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span>
                          <strong>{link.student_name}</strong> ({link.student_no}) ·{" "}
                          <span className={`rounded-full px-1.5 py-0.5 ${badge(link.status)}`}>{link.status}</span>
                          {link.pause_reason ? ` · ${link.pause_reason}` : ""}
                        </span>
                        <span className="flex gap-1">
                          {link.status === "pending" ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                void act(async () => {
                                  const result = await api<{ message: string }>(`/parentconnect/links/${link.id}/verify`, { method: "POST" });
                                  return result.message;
                                })
                              }
                              className="rounded border border-emerald-300 bg-white px-2 py-0.5 text-emerald-800"
                            >
                              Verify
                            </button>
                          ) : null}
                          {link.status === "verified" || link.status === "paused" ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                void act(async () => {
                                  const result = await api<{ message: string }>(`/parentconnect/links/${link.id}/revoke`, {
                                    method: "POST",
                                    body: { reason: "Revoked by the office" },
                                  });
                                  return result.message;
                                })
                              }
                              className="rounded border border-slate-300 bg-white px-2 py-0.5"
                            >
                              Revoke
                            </button>
                          ) : null}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              void act(async () => {
                                const result = await api<{ message: string }>(`/parentconnect/links/${link.id}/consents`, {
                                  method: "POST",
                                  body: {
                                    topic: topics[0]?.code ?? "fees",
                                    granted: !(link.consents ?? []).find((c) => c.topic === (topics[0]?.code ?? "fees"))?.granted,
                                    note: "Changed by the office",
                                  },
                                });
                                return result.message;
                              })
                            }
                            className="rounded border border-slate-300 bg-white px-2 py-0.5"
                          >
                            Change consent
                          </button>
                        </span>
                      </div>
                      {(link.consents ?? []).length > 0 ? (
                        <p className="mt-1 text-slate-600">
                          Consent:{" "}
                          {(link.consents ?? [])
                            .map((c) => `${c.topic} ${c.granted ? "yes" : "no"}`)
                            .join(" · ")}
                        </p>
                      ) : (
                        <p className="mt-1 text-slate-500">No consent yet.</p>
                      )}
                    </div>
                  ))
                )}
              </li>
            ))}
          </ul>
        </Panel>

        <Panel title="Templates (versioned, approved by the registrar)">
          <div className="grid gap-2 sm:grid-cols-2">
            <input value={tCode} onChange={(event) => setTCode(event.target.value)} placeholder="Code, e.g. FEE-DUE-01" className="rounded-md border border-slate-300 px-2 py-1.5" />
            <input value={tName} onChange={(event) => setTName(event.target.value)} placeholder="Name" className="rounded-md border border-slate-300 px-2 py-1.5" />
            <select value={tTopic} onChange={(event) => setTTopic(event.target.value)} className="rounded-md border border-slate-300 px-2 py-1.5">
              {topics.map((item) => (
                <option key={item.code} value={item.code}>
                  {item.name}
                </option>
              ))}
            </select>
            <input value={tTitle} onChange={(event) => setTTitle(event.target.value)} placeholder="Title" className="rounded-md border border-slate-300 px-2 py-1.5" />
          </div>
          <textarea
            rows={2}
            value={tBody}
            onChange={(event) => setTBody(event.target.value)}
            placeholder="Dear guardian of {student_name}, ... (no amounts, no long numbers)"
            className="w-full rounded-md border border-slate-300 p-2"
          />
          <button
            type="button"
            disabled={busy || !tCode.trim() || !tName.trim() || !tTitle.trim() || !tBody.trim()}
            onClick={() =>
              void act(async () => {
                const result = await api<{ message: string }>("/parentconnect/templates", {
                  method: "POST",
                  body: { code: tCode, name: tName, topic: tTopic, title: tTitle, body: tBody },
                });
                setTCode("");
                setTName("");
                setTTitle("");
                setTBody("");
                return result.message;
              })
            }
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50"
          >
            Save draft template
          </button>
          <ul className="space-y-1">
            {templates.length === 0 ? (
              <li className="text-slate-600">No template yet. Save a draft template above.</li>
            ) : null}
            {templates.map((tpl) => (
              <li key={tpl.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 p-2">
                <div>
                  <p className="font-medium text-slate-900">
                    {tpl.code} v{tpl.version_no} · {tpl.title}
                  </p>
                  <p className="text-xs text-slate-500">
                    {tpl.topic} · {tpl.language} ·{" "}
                    <span className={`rounded-full px-1.5 py-0.5 ${badge(tpl.status)}`}>{tpl.status}</span>
                  </p>
                </div>
                {tpl.status === "draft" && canApprove ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void act(async () => {
                        const result = await api<{ message: string }>(`/parentconnect/templates/${tpl.id}/approve`, { method: "POST" });
                        return result.message;
                      })
                    }
                    className="rounded-md bg-emerald-600 px-2 py-1 text-xs text-white"
                  >
                    Approve
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </Panel>
      </div>
    </div>
  );
}
