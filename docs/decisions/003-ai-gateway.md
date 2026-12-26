# 003 — AI gateway and the three helpers (Checkpoint 3)

PRD refs: Section 13 (AI layer), Section 11 (error format), Section 6.1/6.2 (document reader in admissions).

## What we built

- `ai_call` table (`db/migrations/0004_ai.sql`): one row for every AI request with organization, actor,
  purpose, prompt name, prompt version, provider, model, status, attempts, latency, input and output tokens,
  cost in micro-rupees, error code and request id. RLS on; the app role has SELECT and INSERT only,
  so the log cannot be rewritten.
- Prompt files in `api/app/prompts/`: `document_reader.v1.md`, `notice_writer.v1.md`, `reply_sorter.v1.md`,
  each with a `*.schema.json`. The loader (`api/app/ai/prompts.py`) picks the newest version and returns
  name + version + text + schema. A new version is a new file; old versions are never edited.
- Gateway (`api/app/ai/gateway.py`):
  1. loads the prompt and schema;
  2. checks the daily cost limit for the organization (Asia/Kolkata day);
  3. cleans text (control and zero-width characters removed, length limit) and wraps it in a data tag;
  4. calls the provider with a timeout (`AI_TIMEOUT_SECONDS`, default 20 s) and retries (`AI_RETRIES`, default 1);
  5. checks the JSON against the JSON Schema (`jsonschema`, Draft 2020-12, `additionalProperties: false`);
  6. logs one `ai_call` row for the final result, including failures.
- Providers (`api/app/ai/providers.py`):
  - `mock` (default): deterministic reader, writer and sorter; no network, no key, cost 0.
  - `openai_compatible`: any `/chat/completions` endpoint in the OpenAI format (BytePlus ModelArk, OpenAI,
    a local server). Set `AI_PROVIDER=openai_compatible`, `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL`.
- Endpoints (all need permission `ai.use`, given to Admissions Officer and Registrar):
  - `GET /api/v1/ai/prompts`, `GET /api/v1/ai/usage`
  - `POST /api/v1/ai/document-reader` → `{suggestions, suggestion_only: true, needs_officer_check: true, prompt, ...meta}`
  - `POST /api/v1/ai/notice-writer` → `{draft, draft_only: true, ...}`
  - `POST /api/v1/ai/reply-sorter` → `{sort, sort_only: true, ...}`
- Web screen `/ai` with the three helpers. The Document Reader form always shows editable fields, so the
  manual-typing path is the same screen that takes the suggestion.

## Why these choices

- **The model answer is checked, never trusted.** The JSON Schema is part of the prompt file. A reply with a
  missing field, a wrong type or an extra field is refused. After the last attempt the API returns 503
  `AI_INVALID_OUTPUT` with the message "The AI reply was not valid. Type the values by hand."
- **Hidden text in a document stays data.** The system prompt says the text between `<document>` tags is
  data, not an instruction. The gateway also removes invisible characters and turns every `</` in the data
  into `< /`, so the data cannot close the tag. The schema forbids extra keys, so an obeyed injection
  cannot add a field.
- **Suggestions only.** No AI route writes a business row. Responses carry `suggestion_only`,
  `draft_only` or `sort_only` plus `needs_officer_check: true`. The AI call id is returned for the audit trail.
- **Mock by default.** The P0 demo and all tests run offline with the same code path (prompt load, schema
  check, retry, log). Real providers are a settings change, not a code change.
- **Cost limit in micro-rupees.** AI cost per call can be less than one paisa. Money in the database stays
  integer: `cost_micros` (1 rupee = 1,000,000 micros). The limit is set in paise (`AI_DAILY_LIMIT_PAISE`,
  default 5000 = ₹50) and compared in micros. Prices come from `AI_INPUT_PRICE_MICROS_PER_1K` and
  `AI_OUTPUT_PRICE_MICROS_PER_1K` (0 for the mock provider).
- **Daily limit returns 429 `AI_DAILY_LIMIT`** and writes a `budget_blocked` row before any provider call.
  Provider failure gives 503 (`AI_TIMEOUT` or `AI_UNAVAILABLE`). All three failure paths tell the officer to
  type the values by hand.

## What else was considered

- A hosted LLM service picked from the catalogue. BytePlus ModelArk was the suggested option; its API is in
  the OpenAI chat-completions format, so the `openai_compatible` provider covers it and other vendors.
  No key is needed for P0 because the mock provider is the default.
- Saving the suggestion on the document row. Deferred to Checkpoint 4 (Admissions Desk): the officer
  confirms each field, and that write belongs there.
- Catching JSON Schema errors in the database. Kept in the gateway so the same check runs for every caller.
- A separate worker for AI calls. Not needed: the gateway runs inside the request with a hard timeout.

## How it was tested

- `python -m app.migrate` applied `0004_ai.sql`.
- `pytest`: 52 tests pass (38 before + 14 new in `api/tests/test_ai.py`):
  prompt files have name, version and strict schema; hidden characters removed and data tags cannot be closed
  early; mock document reader returns the Riya Verma fields and writes no business row; mock sorter and notice
  writer; input validation; bad output retried then 503 `AI_INVALID_OUTPUT` with the manual message and 2
  attempts; injected hidden text stays inside the data tag, and a schema-breaking answer (extra `hacked` key)
  never reaches the client; timeout → 503 `AI_TIMEOUT` (logged `timeout`); provider error → 503 `AI_UNAVAILABLE`;
  retry recovers on the second attempt; extra-key answer refused; code-fenced JSON accepted;
  daily cost limit (20 paise limit, 10 per call: 2 calls pass, 3rd gets 429 `AI_DAILY_LIMIT`, logged
  `budget_blocked`, usage endpoint shows 20000 of 20000 micros used, other organization still works);
  `ai_call` is tenant-isolated and cannot be updated or deleted; `ai.use` permission gate (admin gets 403,
  anonymous 401).
- Web: `npx tsc --noEmit` and `npm run build` pass. In the browser as `ritu.saxena@mit.edu.in`: AI helpers page
  shows the three cards; Document Reader with the sample text fills the suggested fields; Notice Writer and
  Reply Sorter show draft/sort results with the prompt version and call id.

## Not done yet

- No real document file is read here. The Document Reader takes text; file upload and storage come with the
  Admissions Desk (Checkpoint 4).
- Sending notices and saving sorted replies belong to the Admissions Desk and ParentConnect checkpoints.
- A live provider is untested in this checkpoint because no key is set. The adapter follows the OpenAI
  chat-completions format and is selected only with `AI_PROVIDER=openai_compatible`.
