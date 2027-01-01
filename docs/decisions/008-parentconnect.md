# 008 — ParentConnect (CI-M3, CI-S6)

**What:** Checkpoint 8 adds guardian links, consent history, notice templates, notice preview and send, quiet hours, weekly limit with summary, approvals, delivery status, guardian replies and the guardian portal.

**Why:**

- Consent before guardian messages is a PRD rule. Consent lives in `guardian_consent` as append-only rows (one row per change per topic). The app role has SELECT and INSERT only, so history cannot be changed or deleted. The latest row per link and topic is the current choice.
- The preview and the send use the same evaluator (`evaluate_recipients`) and the worker checks the link and the latest consent again just before each email (AC2). A withdrawal after the preview gives `skipped_consent` and no email.
- Each guardian is one contact row (`guardian`). `user_id` is optional: guardians without a portal login still get email. One guardian can link to more than one student, but the pair (student, guardian) is unique.
- The guardian is chosen as the account for CI-S6. The portal reads only students with a verified or paused link for that guardian. Any other student id returns 404 (AC3).
- Quiet hours are 20:00 to 08:00 on the send time. The queue step stores `scheduled_for` = next 08:00 for normal notices and returns the time; urgent notices are sent at once. The worker only sends deliveries whose `scheduled_for` has passed.
- The weekly limit counts distinct normal notices per guardian in the last 7 days (queued, sending, sent, partially sent). When 3 exist, the next normal notice is combined: the original notice gets a `combined_summary` row and one summary notice per guardian per week carries the portal and email copy.
- Least information: template text is checked for amounts (`₹`, `Rs`, `INR` with a number, or 4+ digits) and for placeholders outside `{student_name}` and `{institution}`. Rejected with 422.
- More than 100 recipients, or an urgent notice, sets `awaiting_approval`. The Registrar approves with the existing `application.approve` permission; the person who prepared the notice gets 403 `SELF_APPROVAL`.
- The 18th birthday check pauses the link in the worker and when the portal opens. A paused link keeps the student's page visible with a short message, stops email, and stops consent changes.
- Wrong number block stops all messages at once, cancels waiting deliveries to `skipped_guardian_blocked` and opens a task for the office.
- The email adapter writes to the local mail catcher table `email_catcher`. `MAIL_PROVIDER=down` simulates provider failure: email rows become `email_delayed`, the portal card stays, and the worker retries up to 3 attempts. The notice stays `queued` or `sending` while retries remain.
- "Pay instalment" shows bank transfer steps with the application number as reference. Online payment is P1 (checkpoint 14); the portal says so.
- Hindi: the schema, API and portal carry `language` and a language choice; English templates are seeded in P0, Hindi templates come in P1.

**What else was considered:**

- Separate consent table per topic: rejected, one append-only table with a `topic` column keeps the history in one place.
- Sending at queue time and hiding emails during quiet hours: rejected, the database would show sent when nothing was sent. Scheduling the delivery row keeps the status honest.
- Reusing users for guardians only: rejected, many guardians will never sign in and need email only.

**How it was tested:** `api/tests/test_parentconnect.py` (10 tests): pure engine rules; AC1 preview (34 students, 29 permitted to send, 5 not sent with reasons) and AC2 consent withdrawn after preview gives `skipped_consent` with 28 emails in the catcher; quiet hours schedule; >100 recipients and urgent approval with 403 `SELF_APPROVAL`; weekly limit with one summary notice; AC3 portal cards, receipt PDF, reply 1,000-character limit, staff reply and close, cross-student 404; masked delivery CSV; 18th birthday pause; wrong number block and task; template versioning and approval, link uniqueness, verify and revoke; roles, tenant isolation, append-only consent and mail-down delay with retry. Full API suite: 111 passed. Web: `npx tsc --noEmit` and `npm run build` pass (24 routes).

**Requirements affected:** PRD 6.3, 9.6/CI-S6, 12.6; acceptance criteria AC1 to AC4; tests T-07 and T-10.
