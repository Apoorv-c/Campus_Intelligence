# Known limitations (P0 demo build)

This build is ready for the student demonstration (PRD 18.1). It is not ready
for a customer pilot or production (PRD 18.2, 18.3). The gaps below are known
and on purpose.

## Scope

- Only the P0 modules are built: Admissions Desk, Campus Finance, Faculty
  Intelligence, TimeTable AI, ParentConnect, registrar overview and reports.
  The P1 modules are not built: Campus Admin (room bookings, service requests),
  Campus Knowledge (policy answers with sources), Placement Intelligence,
  Hindi notices, online payment gateway, department dashboards.
- One organization (Malwa Institute of Technology and Skills) with one campus.
  Several campuses in one organization are a P2 item.
- Section placement has no dedicated screen yet. The case study seed places
  Riya Verma in BCA Section A, and the end-to-end test sets the section on the
  student record directly.

## AI helpers

- The default AI provider is the built-in mock (`AI_PROVIDER=mock`). The
  `openai_compatible` provider path is written but was not tested against a
  live vendor in this build.
- Document Reader, Notice Writer and Reply Sorter give suggestions only. A
  person still checks and saves every value; failed or invalid answers show a
  503 message that tells the officer to type the values by hand.
- Reply office routing (fees, admissions, examinations) uses keyword rules,
  not AI.

## Email, messages and notices

- Email goes to the local mail catcher table `email_catcher` (`MAIL_PROVIDER=catcher`).
  No real SMTP, SMS or WhatsApp provider is connected. `MAIL_PROVIDER=down`
  simulates an outage so deliveries show `email_delayed` and retry.
- Quiet hours (20:00 to 08:00) and weekly counts use the server clock in UTC.
- Normal notices are capped at 3 per guardian per week; more go into one
  summary. Urgent notices skip quiet hours and need a second person.
- Notices are English only in P0. Hindi templates are P1.
- The guardian portal shows "Pay instalment" steps; no online payment is taken.
  Refunds and waivers are approval records only, with no payout integration.
- The public enquiry form has no login. Uploading documents and checking them
  is done by the Admissions Officer.

## Timetable and finance

- The timetable solver is a heuristic with backtracking and a step and time
  cap. It does not optimise teacher preferences (P2).
- ICS and PDF exports are small one-page files for display and demo.
- Bank lines come from statement CSV files only. No live bank feed.
- Document files sit in a private local folder (`api/storage`, not in git),
  not in an object bucket. There is no backup or restore drill yet.

## Workers and hosting

- The offer expiry worker, the outbox worker and the ParentConnect sender run
  inside the API process (one API process for the demo). Each also has a CLI
  with `--once` for a separate worker process. Multi-process scaling was not
  tested.
- The demo runs on the local computer at `127.0.0.1`. Public hosting, HTTPS,
  and the deployment URL for the demonstration are not part of this build.
- No load or performance test (PRD T-22: 400 users, 50 uploads a minute) was
  run.
- A classmate can set the project up from the README in about 10 minutes on a
  machine that already has Docker Desktop, Python 3.12+ and Node 20+. A cold
  Docker image pull and `npm install` add time that depends on the network.

## Security and privacy

- Login locks an account after 5 failed tries; sessions last 10 hours in an
  HttpOnly cookie. There is no rate limiting on other endpoints, no multi-factor
  login and no password reset by email.
- Every refused permission call writes an `access.denied` row to the audit log.
  The audit log is insert-only and has no retention or archive policy yet.
- Tenant isolation uses PostgreSQL row-level security and the API role
  `campus_app`. An independent security review outside the team is still a
  18.2 item.
- Screens are responsive at 390, 768 and 1440 px. A full WCAG accessibility
  audit was not done; the guardian portal is phone first with large text and
  one column.

## Tests

- API tests use pytest against the real PostgreSQL database. Pure rules
  (seats, fee plan, match points, overlap, timetable checks, load) have unit
  tests. One end-to-end test follows Riya Verma from enquiry to published
  timetable. One security test tries every demo role against every office.
- Browser automation (Playwright / Vitest) is not set up in P0. Width checks
  at 390, 768 and 1440 px were done by hand in the desktop browser preview.
- The AI evaluation on labelled documents and policy questions (PRD Section
  17) is not built; the mock provider has fixed answers for the demo.
