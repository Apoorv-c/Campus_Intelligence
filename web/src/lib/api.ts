"use client";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "";

export type ErrorBody = {
  code: string;
  message: string;
  fields?: Record<string, string>;
  request_id?: string | null;
};

export class ApiFailure extends Error {
  status: number;
  code: string;
  fields: Record<string, string>;
  requestId: string | null;

  constructor(status: number, body: ErrorBody) {
    super(body.message);
    this.status = status;
    this.code = body.code;
    this.fields = body.fields ?? {};
    this.requestId = body.request_id ?? null;
  }
}

type Options = {
  method?: string;
  body?: unknown;
  raw?: string;
  contentType?: string;
  version?: number;
  headers?: Record<string, string>;
};

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.raw !== undefined) headers["Content-Type"] = options.contentType ?? "text/csv";
  if (options.version !== undefined) headers["If-Match"] = `"${options.version}"`;
  if (options.headers) Object.assign(headers, options.headers);

  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/v1${path}`, {
      method: options.method ?? "GET",
      headers,
      credentials: "include",
      body:
        options.raw !== undefined
          ? options.raw
          : options.body !== undefined
            ? JSON.stringify(options.body)
            : undefined,
    });
  } catch {
    throw new ApiFailure(0, {
      code: "NETWORK",
      message: "Cannot reach the API. Check that it is running.",
    });
  }

  if (res.status === 204) return undefined as T;

  const text = await res.text();
  let json: unknown = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }

  if (!res.ok) {
    const error = (json as { error?: ErrorBody } | null)?.error;
    throw new ApiFailure(
      res.status,
      error ?? { code: "ERROR", message: `The request failed (${res.status}).` },
    );
  }
  return json as T;
}

export type SessionUser = {
  id: string;
  email: string;
  full_name: string;
  role: string;
  version: number;
};

export type Session = {
  user: SessionUser;
  organization: { id: string; name: string };
  permissions: string[];
};

export type Paged<T> = { items: T[]; next_cursor: string | null };
