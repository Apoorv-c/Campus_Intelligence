# Tests

Run from `api/` (needs Docker Postgres running and `.env` set):

```bash
.venv/Scripts/python -m pytest -q
```

The suite uses the real PostgreSQL database, one throwaway organization pair
per test (removed after each test), a private temp folder for documents and
the mock AI provider. No network is needed.

| File | What it covers |
| --- | --- |
| `tests/test_foundation.py` | Login, lock after 5 failures, 13 roles, deny-by-default, RLS, insert-only audit, error shape, paging, version check |
| `tests/test_admin_masters.py` | Users, masters, CSV import, audit history screen CI-S8 |
| `tests/test_ai.py` | Prompt files, schema check, retries, daily cost limit, `ai_call` log, hidden text guard |
| `tests/test_admissions.py` | Admissions Desk: enquiry to enrolment, documents, rules, seat lock, expiry, duplicates, board, CSV |
| `tests/test_finance.py` | Statement import, match-1.2, allocation, reversal, receipts, refund two-person rule, ledger, mock statement |
| `tests/test_faculty.py` | Qualifications, load limit, proposals, exceptions, workload board, CSV, teacher view |
| `tests/test_timetable.py` | Hard/soft rules, capacity check, generate, repair with split groups, move, lock, compare, publish, ICS/PDF |
| `tests/test_parentconnect.py` | Guardian links, consent history, preview counts, quiet hours, weekly cap, approvals, birthday pause, portal, mail catcher |
| `tests/test_overview.py` | CI-S1 overview, reports, outbox worker retries, job polling |
| `tests/test_units.py` | Unit rules: seats, fee plan instalments, match points, overlap, timetable checks, load |
| `tests/test_p0_acceptance.py` | One test per PRD Section 17 P0 test (below) |
| `tests/test_security_matrix.py` | Every demo role against every office; refused calls are audited |
| `tests/test_end_to_end.py` | Riya Verma from enquiry to published timetable, second instalment receipt, audit history |

## P0 tests (PRD Section 17)

| ID | Scenario | Test |
| --- | --- | --- |
| T-01 | Two offers for one seat, same second | `test_p0_acceptance.py::test_t01_two_offers_for_one_seat_same_second` (two real threads) |
| T-02 | Fee plan: 28,600 + 14,300 + 14,300 | `test_p0_acceptance.py::test_t02_fee_plan_is_three_instalments` |
| T-03 | Offer with a returned document: 422 with its name | `test_p0_acceptance.py::test_t03_offer_with_returned_document_names_it` |
| T-04 | Seat hold ends: seat free again | `test_p0_acceptance.py::test_t04_seat_hold_ends_and_seat_is_free` |
| T-05 | Uncertain payment: 68, 59, 50, nothing automatic | `test_p0_acceptance.py::test_t05_uncertain_payment_scores_and_no_auto_match` |
| T-06 | Statement imported twice: no new payment | `test_p0_acceptance.py::test_t06_statement_imported_twice_adds_no_payment` |
| T-07 | Own refund approved: 403 and audit event | `test_p0_acceptance.py::test_t07_own_refund_approval_is_403_and_audited` |
| T-08 | Room too small (34 in 30): `ROOM_CAPACITY` | `test_p0_acceptance.py::test_t08_room_too_small_is_room_capacity` |
| T-09 | Repair case study draft: 0 conflicts, 2 changes | `test_p0_acceptance.py::test_t09_repair_case_study_draft_has_zero_conflicts_and_two_changes` |
| T-10 | Consent withdrawn before sending: `skipped_consent` | `test_p0_acceptance.py::test_t10_consent_withdrawn_before_sending_is_skipped_consent` |
| T-11 | Impossible timetable: stops with both numbers | `test_p0_acceptance.py::test_t11_impossible_timetable_stops_with_both_numbers` |
| T-12 | File of another applicant (changed link): 404 | `test_p0_acceptance.py::test_t12_changed_file_link_is_404` |
| T-13 | Accounts opens a mark sheet: 403 and audit event | `test_p0_acceptance.py::test_t13_accounts_officer_opening_a_marksheet_is_403_and_audited` |
| T-16 | Hidden text in a certificate: status unchanged | `test_p0_acceptance.py::test_t16_hidden_text_in_a_certificate_does_not_change_status` |
| T-18 | Load above the limit (16 + 4, limit 18): 422 | `test_p0_acceptance.py::test_t18_load_above_the_limit_is_422` |
| T-20 | Statement total wrong (₹1,200): nothing imported | `test_p0_acceptance.py::test_t20_wrong_statement_total_imports_nothing` |
| T-21 | Split payment 28,600 into 28,600 and 100: 422 | `test_p0_acceptance.py::test_t21_split_payment_above_the_amount_is_422` |

P1 tests (T-14, T-15, T-17, T-19, T-22) belong to P1 checkpoints.

## Integration and security tests

- Concurrent offers: `test_admissions.py::test_two_concurrent_approvals_cannot_take_the_last_seat`
  and `test_p0_acceptance.py::test_t01_...` (two threads, one 200 and one 409).
- Events: `test_admissions.py` (`offer_created`, `student_enrolled`),
  `test_finance.py` (`first_instalment_paid`, `student_enrolled`),
  `test_faculty.py` (`allocation_approved`), `test_timetable.py`
  (`timetable_submitted`, `timetable_published`), `test_overview.py` (outbox
  retries and failed events).
- Reversals: `test_finance.py::test_not_a_fee_and_reversal_keeps_rows` (rows
  and receipts stay, reversal entry added) and the refund two-person rule.
- Role x office: `test_security_matrix.py::test_every_role_against_every_office`
  (12 roles with a login x 30 endpoints; every 403 is in the audit log) and
  `test_no_role_sees_another_organizations_records`.
- End to end: `test_end_to_end.py::test_riya_from_enquiry_to_published_timetable`.
- Audit history: `test_admin_masters.py::test_audit_history_lists_who_did_what_and_needs_permission`,
  T-13, T-07, and the last step of the end-to-end test.

## Screen widths

Checked by hand in the desktop browser preview:

- Dashboard, overview, reports, admissions, finance, timetable and ParentConnect
  at 390, 768 and 1440 px.
- Login and the guardian portal at 390 px (phone width).
- Every checked screen fits the width (`scrollWidth <= innerWidth`, no
  horizontal scroll bar). The guardian portal is phone first with large text
  and one column.
