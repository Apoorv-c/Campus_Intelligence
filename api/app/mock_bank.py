"""Mock bank statement generator (PRD Section 16.1).

Makes an invented bank CSV and a separate truth file. The truth file says the
correct owner of each line. Keep it apart: never send it to the matching code.
Use it afterwards to count right, wrong and unresolved matches.

Usage (from api/):
    python -m app.mock_bank --lines 40 --out sample_data
    python -m app.mock_bank --lines 60 --out sample_data --wrong-total
    python -m app.mock_bank --lines 60 --out sample_data --repeat-from sample_data/statement_old.csv

Settings (PRD 16.1):
- lines                 number of lines in the statement
- with_reference_percent share of narrations that contain an application or student number
- name_variation        high: initials, missing surname and shop names
- repeat_lines          lines copied from an earlier file (with --repeat-from)
- wrong_total           break the closing balance on purpose
- truth_file            truth/truth_<stamp>.csv, in its own folder
"""

from __future__ import annotations

import argparse
import csv
import io
import random
from datetime import date, timedelta
from pathlib import Path

HEADER = ["value_date", "direction", "amount", "bank_reference", "narration"]
TRUTH_HEADER = ["line_no", "bank_reference", "correct_owner", "expected_amount_paise"]

# Demo people only (PRD case study names and a few invented students).
PEOPLE = [
    ("Riya Verma", "APP-2026-0187", "STU-26-0001", "SANJAY KUMAR VERMA"),
    ("Rahul Verma", "APP-2026-0171", "STU-26-0002", "SURESH VERMA"),
    ("Kavita Jain", "APP-2026-0192", "STU-26-0003", "MAHESH JAIN"),
    ("Aarav Sharma", "APP-2026-0204", "STU-26-0004", "DINESH SHARMA"),
    ("Priya Patel", "APP-2026-0211", "STU-26-0005", "KIRAN PATEL"),
    ("Mohit Yadav", "APP-2026-0225", "STU-26-0006", "RAMESH YADAV"),
]
INSTALMENT_RUPEES = [28600, 14300, 14300, 28600, 14300]
MODES = ["UPI", "NEFT", "IMPS"]


def _variation(name: str, rng: random.Random, high: bool) -> str:
    if not high:
        return name
    roll = rng.random()
    words = name.split()
    if roll < 0.30 and len(words) >= 2:
        return f"{words[0][0]} {words[-1]}"
    if roll < 0.50:
        return words[0]
    if roll < 0.60:
        return f"{words[-1]} GENERAL STORE"
    return name


def _read_repeat_rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def generate(
    *,
    lines: int = 40,
    with_reference_percent: int = 45,
    name_variation: str = "high",
    repeat_rows: list[dict] | None = None,
    repeat_lines: int = 0,
    wrong_total: bool = False,
    closing_paise: int | None = None,
    seed: int | None = 7,
    today: date | None = None,
) -> dict:
    """Return the statement CSV text, the truth CSV text and the totals."""
    rng = random.Random(seed if seed is not None else date.today().toordinal())
    day = today or date.today()
    high = name_variation == "high"

    repeats: list[dict] = []
    if repeat_lines > 0 and repeat_rows:
        repeats = repeat_rows[:repeat_lines]

    new_count = max(0, lines - len(repeats))
    rows: list[dict] = []
    truth: list[dict] = []
    seen_refs: set[str] = set()

    def next_reference() -> str:
        while True:
            ref = str(rng.randint(100000000000, 999999999999))
            if ref not in seen_refs:
                seen_refs.add(ref)
                return ref

    for old in repeats:
        ref = str(old.get("bank_reference") or next_reference())
        seen_refs.add(ref)
        rows.append(
            {
                "value_date": str(old.get("value_date") or day.isoformat()),
                "direction": str(old.get("direction") or "credit"),
                "amount": str(old.get("amount") or "0.00"),
                "bank_reference": ref,
                "narration": str(old.get("narration") or "REPEAT LINE"),
            }
        )
        truth.append(
            {
                "line_no": len(rows),
                "bank_reference": ref,
                "correct_owner": "already_known",
                "expected_amount_paise": _rupees_to_paise(rows[-1]["amount"]),
            }
        )

    for _ in range(new_count):
        full_name, app_no, student_no, guardian = rng.choice(PEOPLE)
        amount = rng.choice(INSTALMENT_RUPEES)
        value_date = day - timedelta(days=rng.randint(0, 25))
        mode = rng.choice(MODES)
        narrative_name = _variation(guardian if rng.random() < 0.7 else full_name, rng, high)
        use_ref = rng.randint(1, 100) <= with_reference_percent
        if use_ref:
            tag = app_no if rng.random() < 0.6 else student_no
            narration = f"{mode}-{narrative_name}-{tag} COLLEGE FEE"
        else:
            narration = f"{mode}-{narrative_name}-COLLEGE FEE"
        if len(narration) > 200:
            narration = narration[:200]
        ref = next_reference()
        rows.append(
            {
                "value_date": value_date.isoformat(),
                "direction": "credit",
                "amount": f"{amount:.2f}",
                "bank_reference": ref,
                "narration": narration,
            }
        )
        truth.append(
            {
                "line_no": len(rows),
                "bank_reference": ref,
                "correct_owner": app_no if use_ref else "",
                "expected_amount_paise": amount * 100,
            }
        )

    # One debit line (bank charge) in a normal statement: not a fee.
    if new_count > 0:
        charge_date = day - timedelta(days=1)
        ref = next_reference()
        rows.append(
            {
                "value_date": charge_date.isoformat(),
                "direction": "debit",
                "amount": "25.00",
                "bank_reference": ref,
                "narration": "BANK CHARGES SMS ALERT",
            }
        )
        truth.append(
            {
                "line_no": len(rows),
                "bank_reference": ref,
                "correct_owner": "not_a_fee",
                "expected_amount_paise": 2500,
            }
        )

    credits = sum(_rupees_to_paise(r["amount"]) for r in rows if r["direction"] == "credit")
    debits = sum(_rupees_to_paise(r["amount"]) for r in rows if r["direction"] == "debit")
    opening_paise = 50000000  # INR 5,00,000.00
    computed_closing = opening_paise + credits - debits
    if closing_paise is None:
        closing_paise = computed_closing
    if wrong_total:
        # Break the closing balance by INR 1,200 (PRD test T-20).
        closing_paise = computed_closing - 120000

    statement_text = _to_csv(HEADER, rows)
    truth_text = _to_csv(TRUTH_HEADER, truth)
    return {
        "statement_csv": statement_text,
        "truth_csv": truth_text,
        "opening_paise": opening_paise,
        "closing_paise": closing_paise,
        "computed_closing_paise": computed_closing,
        "credits_paise": credits,
        "debits_paise": debits,
        "lines": len(rows),
    }


def _rupees_to_paise(raw: str) -> int:
    from decimal import Decimal

    return int(Decimal(str(raw).replace(",", "").strip()) * 100)


def _to_csv(header: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=header, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def run() -> None:
    parser = argparse.ArgumentParser(description="Make a mock bank statement CSV and a truth file.")
    parser.add_argument("--lines", type=int, default=40)
    parser.add_argument("--with-reference-percent", type=int, default=45)
    parser.add_argument("--name-variation", choices=["high", "none"], default="high")
    parser.add_argument("--repeat-lines", type=int, default=0)
    parser.add_argument("--repeat-from", type=Path, default=None, help="Earlier statement CSV to repeat lines from.")
    parser.add_argument("--wrong-total", action="store_true")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path, default=Path("sample_data"))
    args = parser.parse_args()

    repeated = _read_repeat_rows(args.repeat_from) if args.repeat_from else []
    result = generate(
        lines=args.lines,
        with_reference_percent=args.with_reference_percent,
        name_variation=args.name_variation,
        repeat_rows=repeated,
        repeat_lines=args.repeat_lines,
        wrong_total=args.wrong_total,
        seed=args.seed,
    )
    stamp = date.today().strftime("%Y%m%d")
    out_dir: Path = args.out
    truth_dir = out_dir / "truth"
    out_dir.mkdir(parents=True, exist_ok=True)
    truth_dir.mkdir(parents=True, exist_ok=True)
    statement_path = out_dir / f"statement_{stamp}.csv"
    truth_path = truth_dir / f"truth_{stamp}.csv"
    statement_path.write_text(result["statement_csv"], encoding="utf-8")
    truth_path.write_text(result["truth_csv"], encoding="utf-8")
    print(f"statement file: {statement_path} ({result['lines']} lines)")
    print(f"truth file (keep apart): {truth_path}")
    print(f"opening paise: {result['opening_paise']}")
    print(f"closing paise: {result['closing_paise']}")
    print(
        f"credits paise: {result['credits_paise']}  debits paise: {result['debits_paise']}  "
        f"computed closing paise: {result['computed_closing_paise']}"
    )


if __name__ == "__main__":
    run()
