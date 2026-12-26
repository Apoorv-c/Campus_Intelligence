"use client";

import { useState } from "react";

import { api, ApiFailure } from "../../../lib/api";

type PromptInfo = { name: string; version: number };

type AiMeta = {
  ai_call_id: string;
  provider: string;
  model: string;
  attempts: number;
  input_tokens: number;
  output_tokens: number;
  cost_micros: number;
  latency_ms: number;
  prompt: PromptInfo;
  needs_officer_check: boolean;
};

type DocReply = AiMeta & {
  suggestion_only: boolean;
  suggestions: {
    document_type: string | null;
    candidate_name: string | null;
    date_of_birth: string | null;
    guardian_name: string | null;
    previous_school: string | null;
    board_or_university: string | null;
    marks_percentage: number | null;
    confidence: string;
    notes: string;
  };
};

type NoticeReply = AiMeta & {
  draft_only: boolean;
  draft: { subject: string; body: string; sensitive: boolean; confidence: string };
};

type SortReply = AiMeta & {
  sort_only: boolean;
  sort: {
    category: string;
    urgency: string;
    needs_human: boolean;
    suggested_action: string;
    confidence: string;
  };
};

const DOC_FIELDS: { key: keyof DocFields; label: string; type?: string }[] = [
  { key: "candidate_name", label: "Candidate name" },
  { key: "date_of_birth", label: "Date of birth", type: "date" },
  { key: "guardian_name", label: "Guardian name" },
  { key: "previous_school", label: "Previous school" },
  { key: "board_or_university", label: "Board or university" },
  { key: "marks_percentage", label: "Marks (%)", type: "number" },
  { key: "document_type", label: "Document type" },
  { key: "confidence", label: "AI confidence" },
  { key: "notes", label: "Notes" },
];

type DocFields = {
  document_type: string;
  candidate_name: string;
  date_of_birth: string;
  guardian_name: string;
  previous_school: string;
  board_or_university: string;
  marks_percentage: string;
  confidence: string;
  notes: string;
};

const EMPTY_FIELDS: DocFields = {
  document_type: "",
  candidate_name: "",
  date_of_birth: "",
  guardian_name: "",
  previous_school: "",
  board_or_university: "",
  marks_percentage: "",
  confidence: "",
  notes: "",
};

function hintFor(err: ApiFailure): string {
  if (["AI_INVALID_OUTPUT", "AI_TIMEOUT", "AI_UNAVAILABLE"].includes(err.code)) {
    return "The AI helper did not give a usable answer. Type the values by hand.";
  }
  if (err.code === "AI_DAILY_LIMIT") {
    return "Today's AI limit is reached. Type the values by hand or try again tomorrow.";
  }
  return err.message;
}

function Meta({ meta }: { meta: AiMeta }) {
  return (
    <p className="text-xs text-slate-500">
      Prompt {meta.prompt.name} v{meta.prompt.version} · {meta.provider} / {meta.model} · {meta.attempts}{" "}
      attempt(s) · {meta.latency_ms} ms · call {meta.ai_call_id.slice(0, 8)}
    </p>
  );
}

export default function AiHelpersPage() {
  return (
    <section className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold text-slate-900">AI helpers</h1>
        <p className="mt-1 text-sm text-slate-600">
          The helpers only suggest. Nothing is saved from this screen. An officer checks every value.
          If a helper fails, type the values by hand.
        </p>
      </header>

      <DocumentReaderCard />
      <NoticeWriterCard />
      <ReplySorterCard />
    </section>
  );
}

function DocumentReaderCard() {
  const [documentText, setDocumentText] = useState("");
  const [fileName, setFileName] = useState("");
  const [fields, setFields] = useState<DocFields>(EMPTY_FIELDS);
  const [meta, setMeta] = useState<AiMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function suggest(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMeta(null);
    try {
      const reply = await api<DocReply>("/ai/document-reader", {
        method: "POST",
        body: { document_text: documentText, file_name: fileName },
      });
      const s = reply.suggestions;
      setFields({
        document_type: s.document_type ?? "",
        candidate_name: s.candidate_name ?? "",
        date_of_birth: s.date_of_birth ?? "",
        guardian_name: s.guardian_name ?? "",
        previous_school: s.previous_school ?? "",
        board_or_university: s.board_or_university ?? "",
        marks_percentage: s.marks_percentage === null ? "" : String(s.marks_percentage),
        confidence: s.confidence ?? "",
        notes: s.notes ?? "",
      });
      setMeta(reply);
    } catch (err) {
      setError(err instanceof ApiFailure ? hintFor(err) : "The AI helper did not answer. Type the values by hand.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-base font-semibold text-slate-900">Document Reader</h2>
      <p className="mt-1 text-sm text-slate-600">
        Paste the text of a document. The reader suggests the application fields. Check every value on
        the document before you use it.
      </p>
      <form onSubmit={suggest} className="mt-3 space-y-3">
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Document text</span>
          <textarea
            required
            rows={5}
            value={documentText}
            onChange={(e) => setDocumentText(e.target.value)}
            placeholder={"Name: Riya Verma\nDate of birth: 2008-04-12\nBoard: MP Board\nMarks: 78.6%"}
            className="input mt-1 font-mono text-xs"
          />
        </label>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="font-medium text-slate-700">File name (optional)</span>
            <input
              value={fileName}
              onChange={(e) => setFileName(e.target.value)}
              className="input mt-1"
              placeholder="marksheet.txt"
            />
          </label>
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            {busy ? "Reading..." : "Suggest fields"}
          </button>
          <button
            type="button"
            onClick={() => {
              setFields(EMPTY_FIELDS);
              setMeta(null);
              setError(null);
            }}
            className="rounded-md border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Clear fields
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {error}
        </p>
      )}
      {meta && (
        <div className="mt-3 space-y-1">
          <p className="text-sm font-medium text-slate-700">
            Suggested values (check each one)
          </p>
          <Meta meta={meta} />
        </div>
      )}

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {DOC_FIELDS.map((field) => (
          <label key={field.key} className="block text-sm">
            <span className="font-medium text-slate-700">{field.label}</span>
            <input
              type={field.type ?? "text"}
              value={fields[field.key]}
              onChange={(e) => setFields({ ...fields, [field.key]: e.target.value })}
              className="input mt-1"
            />
          </label>
        ))}
      </div>
    </div>
  );
}

function NoticeWriterCard() {
  const [topic, setTopic] = useState("");
  const [factsText, setFactsText] = useState("");
  const [reply, setReply] = useState<NoticeReply | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function draft(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setReply(null);
    const facts: Record<string, string> = {};
    for (const line of factsText.split("\n")) {
      const index = line.indexOf(":");
      if (index > 0) facts[line.slice(0, index).trim()] = line.slice(index + 1).trim();
    }
    try {
      const res = await api<NoticeReply>("/ai/notice-writer", {
        method: "POST",
        body: { topic, facts },
      });
      setReply(res);
    } catch (err) {
      setError(err instanceof ApiFailure ? hintFor(err) : "The AI helper did not answer. Type the notice by hand.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-base font-semibold text-slate-900">Notice Writer</h2>
      <p className="mt-1 text-sm text-slate-600">
        Write a draft notice from the facts you give. The draft uses only your facts. No message is
        sent from this screen.
      </p>
      <form onSubmit={draft} className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Topic</span>
          <input
            required
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="Second instalment due date"
            className="input mt-1"
          />
        </label>
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Facts (one per line, name: value)</span>
          <textarea
            rows={3}
            value={factsText}
            onChange={(e) => setFactsText(e.target.value)}
            placeholder={"Due date: 10 January 2027\nAmount: ₹14,300"}
            className="input mt-1 font-mono text-xs"
          />
        </label>
        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
          >
            {busy ? "Drafting..." : "Draft notice"}
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {error}
        </p>
      )}
      {reply && (
        <div className="mt-3 space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Draft only</p>
          <p className="font-medium text-slate-900">{reply.draft.subject}</p>
          <p className="whitespace-pre-wrap text-slate-700">{reply.draft.body}</p>
          <p className="text-xs text-slate-500">
            Sensitive: {reply.draft.sensitive ? "yes" : "no"} · Confidence: {reply.draft.confidence}
          </p>
          <Meta meta={reply} />
        </div>
      )}
    </div>
  );
}

function ReplySorterCard() {
  const [message, setMessage] = useState("");
  const [reply, setReply] = useState<SortReply | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function sort(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setReply(null);
    try {
      const res = await api<SortReply>("/ai/reply-sorter", {
        method: "POST",
        body: { message },
      });
      setReply(res);
    } catch (err) {
      setError(err instanceof ApiFailure ? hintFor(err) : "The AI helper did not answer. Sort the message by hand.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-base font-semibold text-slate-900">Reply Sorter</h2>
      <p className="mt-1 text-sm text-slate-600">
        Paste one message from a student or guardian. The sorter suggests a category and who should
        answer. An officer decides.
      </p>
      <form onSubmit={sort} className="mt-3 space-y-3">
        <label className="block text-sm">
          <span className="font-medium text-slate-700">Message</span>
          <textarea
            required
            rows={3}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="I paid the second instalment yesterday but I cannot see the receipt."
            className="input mt-1"
          />
        </label>
        <button
          type="submit"
          disabled={busy}
          className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
        >
          {busy ? "Sorting..." : "Sort message"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {error}
        </p>
      )}
      {reply && (
        <div className="mt-3 space-y-1 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Suggestion only</p>
          <p className="text-slate-900">
            <span className="font-medium">Category:</span> {reply.sort.category} ·{" "}
            <span className="font-medium">Urgency:</span> {reply.sort.urgency} ·{" "}
            <span className="font-medium">Needs a person:</span> {reply.sort.needs_human ? "yes" : "no"} ·{" "}
            <span className="font-medium">Confidence:</span> {reply.sort.confidence}
          </p>
          <p className="text-slate-700">{reply.sort.suggested_action}</p>
          <Meta meta={reply} />
        </div>
      )}
    </div>
  );
}
