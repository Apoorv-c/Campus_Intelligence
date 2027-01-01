"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "../../../lib/api";
import {
  Conversation,
  PortalData,
  errorText,
  inr,
  shortDate,
  shortDateTime,
} from "../../../lib/parentconnect";

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-xl font-semibold text-slate-900">{title}</h2>
      <div className="mt-3 space-y-3 text-lg text-slate-800">{children}</div>
    </section>
  );
}

export default function GuardianPortalPage() {
  const [data, setData] = useState<PortalData | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [showPay, setShowPay] = useState(false);
  const [reply, setReply] = useState("");

  const load = useCallback(
    async (studentId: string | null) => {
      try {
        const query = studentId ? `?student_id=${studentId}` : "";
        const [portal, convs] = await Promise.all([
          api<PortalData>(`/parentconnect/portal${query}`),
          api<{ items: Conversation[] }>("/parentconnect/portal/conversations"),
        ]);
        setData(portal);
        setConversations(convs.items);
        setError(null);
      } catch (err) {
        setError(errorText(err));
      }
    },
    [],
  );

  useEffect(() => {
    void load(selected);
  }, [load, selected]);

  async function act(work: () => Promise<{ message?: string }>) {
    setBusy(true);
    setFlash(null);
    try {
      const result = await work();
      if (result?.message) setFlash(result.message);
      await load(selected);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  if (error && !data) {
    return (
      <p role="alert" className="mx-auto max-w-xl rounded-md border border-red-200 bg-red-50 p-4 text-base text-red-800">
        {error}
      </p>
    );
  }
  if (!data) {
    return <p className="mx-auto max-w-xl text-base text-slate-600">Loading your portal...</p>;
  }

  const student = data.student;
  const cards = data.cards;
  const maxChars = data.reply_max_chars;

  return (
    <div className="mx-auto w-full max-w-xl space-y-5 text-base">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">Parent portal</h1>
        <p className="mt-1 text-base text-slate-600">Welcome, {data.guardian.full_name}</p>
      </header>

      {error ? (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-base text-red-800">
          {error}
        </p>
      ) : null}
      {flash ? (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 p-3 text-base text-emerald-800">
          {flash}
        </p>
      ) : null}

      {data.children.length === 0 ? (
        <Card title="No linked students yet">
          <p>Please contact the institution office to link your child.</p>
        </Card>
      ) : (
        <>
          <Card title={student?.full_name ?? "Your child"}>
            {student ? (
              <>
                <p>
                  {student.programme_code} · {student.student_no}
                  {student.section_name ? ` · Section ${student.section_name}` : ""}
                </p>
                {student.paused ? (
                  <p className="rounded-md border border-amber-200 bg-amber-50 p-3 text-base text-amber-900">
                    {data.message ?? "Access is paused because the student is 18."}
                  </p>
                ) : null}
              </>
            ) : null}
            {data.children.length > 1 ? (
              <label className="block text-base">
                <span className="text-slate-600">Choose a child</span>
                <select
                  value={student?.student_id ?? ""}
                  onChange={(event) => setSelected(event.target.value || null)}
                  className="mt-1 min-h-12 w-full rounded-md border border-slate-300 px-3 py-2 text-lg"
                >
                  {data.children.map((child) => (
                    <option key={child.student_id} value={child.student_id}>
                      {child.full_name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </Card>

          {student && !student.paused && cards ? (
            <>
              <Card title="What I receive">
                <p className="text-base text-slate-600">Choose the messages you want. You can change this at any time.</p>
                {data.consents.map((item) => (
                  <div key={item.topic} className="flex items-center justify-between gap-3 border-b border-slate-100 pb-2 last:border-0">
                    <div>
                      <p className="text-lg font-medium text-slate-900">{item.name}</p>
                      {item.description ? <p className="text-base text-slate-600">{item.description}</p> : null}
                    </div>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void act(() =>
                          api<{ message: string }>("/parentconnect/portal/consent", {
                            method: "POST",
                            body: { student_id: student.student_id, topic: item.topic, granted: !item.granted },
                          }),
                        )
                      }
                      className={`min-h-12 min-w-24 rounded-md px-4 text-base font-medium ${
                        item.granted
                          ? "bg-emerald-600 text-white hover:bg-emerald-700"
                          : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                      }`}
                    >
                      {item.granted ? "On" : "Off"}
                    </button>
                  </div>
                ))}
                <label className="block text-base">
                  <span className="text-slate-600">Language</span>
                  <select
                    disabled={busy}
                    value={data.guardian.preferred_language}
                    onChange={(event) =>
                      void act(() =>
                        api<{ message: string }>("/parentconnect/portal/language", {
                          method: "POST",
                          body: { language: event.target.value },
                        }),
                      )
                    }
                    className="mt-1 min-h-12 w-full rounded-md border border-slate-300 px-3 py-2 text-lg"
                  >
                    {Object.entries(data.languages).map(([code, label]) => (
                      <option key={code} value={code}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
              </Card>

              <Card title="Messages">
                {cards.notices.length === 0 ? (
                  <p className="text-slate-600">{data.message ?? "No new messages"}</p>
                ) : (
                  cards.notices.map((notice) => (
                    <article key={`${notice.notice_id}-${notice.created_at}`} className="rounded-md border border-slate-200 p-3">
                      <h3 className="text-lg font-semibold text-slate-900">{notice.title}</h3>
                      <p className="mt-1 text-base text-slate-600">{shortDateTime(notice.created_at)}</p>
                      <p className="mt-2 whitespace-pre-line">{notice.body}</p>
                    </article>
                  ))
                )}
              </Card>

              <Card title="Fees">
                {cards.fees_error ? <p className="text-red-700">{cards.fees_error}</p> : null}
                {cards.fees ? (
                  <>
                    <p>
                      Total: <strong>{inr(cards.fees.total_paise)}</strong> · Paid: <strong>{inr(cards.fees.paid_paise)}</strong>
                    </p>
                    <p className="text-xl font-semibold text-slate-900">Outstanding: {inr(cards.fees.outstanding_paise)}</p>
                    {cards.fees.next_due ? (
                      <>
                        <p>
                          Next due: {cards.fees.next_due.label} · {inr(cards.fees.next_due.amount_paise)}
                          {cards.fees.next_due.due_on ? ` · by ${shortDate(cards.fees.next_due.due_on)}` : ""}
                        </p>
                        <button
                          type="button"
                          onClick={() => setShowPay((value) => !value)}
                          className="min-h-12 w-full rounded-md bg-blue-600 px-4 text-lg font-medium text-white hover:bg-blue-700"
                        >
                          {showPay ? "Hide payment steps" : "Pay instalment"}
                        </button>
                        {showPay ? (
                          <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-base">
                            <p>{cards.fees.pay_note}</p>
                            <dl className="mt-2 space-y-1">
                              <div className="flex justify-between gap-2">
                                <dt className="text-slate-600">Bank</dt>
                                <dd>{cards.fees.payment_instructions.bank_name ?? "Contact the office"}</dd>
                              </div>
                              <div className="flex justify-between gap-2">
                                <dt className="text-slate-600">Account name</dt>
                                <dd>{cards.fees.payment_instructions.account_name ?? "-"}</dd>
                              </div>
                              <div className="flex justify-between gap-2">
                                <dt className="text-slate-600">Account number</dt>
                                <dd>{cards.fees.payment_instructions.account_number ?? "-"}</dd>
                              </div>
                              <div className="flex justify-between gap-2">
                                <dt className="text-slate-600">Reference</dt>
                                <dd className="font-semibold">{cards.fees.payment_instructions.reference ?? "-"}</dd>
                              </div>
                              <div className="flex justify-between gap-2">
                                <dt className="text-slate-600">Amount</dt>
                                <dd>{inr(cards.fees.next_due.amount_paise)}</dd>
                              </div>
                            </dl>
                            <p className="mt-2 text-slate-600">{cards.fees.payment_instructions.amount_note}</p>
                          </div>
                        ) : null}
                      </>
                    ) : (
                      <p>All instalments are paid. Thank you.</p>
                    )}
                  </>
                ) : cards.fees_error ? null : (
                  <p className="text-slate-600">No fee plan yet. Please contact the accounts office.</p>
                )}
              </Card>

              <Card title="Receipts">
                {cards.receipts.length === 0 ? (
                  <p className="text-slate-600">No receipts yet.</p>
                ) : (
                  cards.receipts.map((receipt) => (
                    <div key={receipt.id} className="flex items-center justify-between gap-3 border-b border-slate-100 pb-2 last:border-0">
                      <div>
                        <p className="text-lg font-medium text-slate-900">{receipt.receipt_no}</p>
                        <p className="text-base text-slate-600">
                          {inr(receipt.amount_paise)} · {shortDate(receipt.issued_on)}
                        </p>
                      </div>
                      <a
                        href={`${receipt.url}`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex min-h-12 items-center rounded-md border border-slate-300 px-4 text-base text-slate-800 hover:bg-slate-50"
                      >
                        Open receipt
                      </a>
                    </div>
                  ))
                )}
              </Card>

              <Card title="Reply to the office">
                <p className="text-base text-slate-600">Write your question. The office will answer.</p>
                <textarea
                  value={reply}
                  maxLength={maxChars}
                  rows={4}
                  onChange={(event) => setReply(event.target.value)}
                  className="w-full rounded-md border border-slate-300 p-3 text-lg"
                  placeholder="Type your message here"
                />
                <p className="text-base text-slate-500">
                  {reply.length} / {maxChars} characters
                </p>
                <button
                  type="button"
                  disabled={busy || reply.trim().length === 0}
                  onClick={() =>
                    void act(async () => {
                      const result = await api<{ message: string }>("/parentconnect/portal/reply", {
                        method: "POST",
                        body: { student_id: student.student_id, body: reply },
                      });
                      setReply("");
                      return result;
                    })
                  }
                  className="min-h-12 w-full rounded-md bg-slate-900 px-4 text-lg font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  Send reply
                </button>
                {conversations.length > 0 ? (
                  <div className="space-y-3 pt-2">
                    <h3 className="text-lg font-semibold text-slate-900">Your conversations</h3>
                    {conversations.map((conv) => (
                      <div key={conv.id} className="rounded-md border border-slate-200 p-3">
                        <p className="text-base text-slate-600">
                          {conv.office} · {conv.status === "closed" ? "Closed" : "Open"} · {shortDateTime(conv.created_at)}
                        </p>
                        {(conv.messages ?? []).map((msg) => (
                          <p key={msg.id} className={`mt-2 text-base ${msg.sender === "guardian" ? "text-slate-800" : "text-blue-900"}`}>
                            <strong>{msg.sender === "guardian" ? "You" : "Office"}:</strong> {msg.body}
                          </p>
                        ))}
                      </div>
                    ))}
                  </div>
                ) : null}
              </Card>

              <Card title="Timetable">
                {cards.timetable.length === 0 ? (
                  <p className="text-slate-600">No timetable published yet.</p>
                ) : (
                  cards.timetable.map((meeting, index) => (
                    <div key={`${meeting.course_code}-${meeting.day_of_week}-${meeting.start_time}-${index}`} className="border-b border-slate-100 pb-2 last:border-0">
                      <p className="text-lg font-medium text-slate-900">{meeting.course_name}</p>
                      <p className="text-base text-slate-700">
                        {meeting.day_name ?? ""} {meeting.start_time}–{meeting.end_time}
                      </p>
                      <p className="text-base text-slate-600">
                        {meeting.room_name ?? "Room to be told"}
                        {meeting.teacher_name ? ` · ${meeting.teacher_name}` : ""}
                      </p>
                    </div>
                  ))
                )}
              </Card>
            </>
          ) : null}
        </>
      )}
    </div>
  );
}
