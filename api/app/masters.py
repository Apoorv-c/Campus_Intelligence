"""Master data: programmes, intakes, sections, rooms, teachers, courses and fee structures.

PRD refs: 5.1 (admin), 6.5 (rooms), 9.8 (masters screens), 12.6.

Routes (all need a signed-in user):
    GET    /api/v1/masters/{kind}            list (cursor paging, filters)
    POST   /api/v1/masters/{kind}            add one (masters.write)
    POST   /api/v1/masters/{kind}/import     add many from CSV, all or nothing (masters.write)
    GET    /api/v1/masters/{kind}/{item_id}  one item
    PATCH  /api/v1/masters/{kind}/{item_id}  change one, needs If-Match (masters.write)
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Body, Depends, Request

from .auth import CurrentUser, require_permission
from .db import app_connection, write_audit
from .errors import AppError
from .paging import decode_cursor, encode_cursor, page_params
from .versioning import check_version, parse_if_match

router = APIRouter(prefix="/masters")

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
ROOM_KINDS = ("classroom", "lab", "seminar")


@dataclass(frozen=True)
class Field:
    type: str
    required: bool = True
    default: Any = None
    min_len: int | None = None
    max_len: int | None = None
    min_val: int | None = None
    max_val: int | None = None
    choices: tuple[str, ...] | None = None
    upper: bool = False
    ref: str | None = None
    ref_label: str | None = None
    pattern: str | None = None
    hint: str | None = None


KINDS: dict[str, dict] = {
    "programmes": {
        "table": "programme",
        "entity": "programme",
        "label": "Programme",
        "plural": "programmes",
        "display": "code",
        "sort": "code",
        "search": ["code", "name"],
        "filters": {"q", "is_active"},
        "unique": (("code",), "A programme with this code already exists."),
        "fields": {
            "code": Field("text", min_len=2, max_len=20, upper=True),
            "name": Field("text", min_len=2, max_len=120),
            "level": Field("text", required=False, max_len=40),
            "duration_years": Field("int", required=False, min_val=1, max_val=6),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": ["code", "name", "level", "duration_years", "is_active"],
    },
    "intakes": {
        "table": "intake",
        "entity": "intake",
        "label": "Intake",
        "plural": "intakes",
        "display": "name",
        "sort": "name",
        "search": ["name", "academic_year"],
        "filters": {"q", "is_active", "programme_id"},
        "unique": (("programme_id", "name"), "This programme already has an intake with this name."),
        "fields": {
            "programme_id": Field("uuid", ref="programme", ref_label="Programme"),
            "name": Field("text", min_len=2, max_len=80),
            "academic_year": Field(
                "text", min_len=4, max_len=9, pattern=r"^\d{4}-\d{2}$", hint="Use the format 2026-27."
            ),
            "starts_on": Field("date", required=False),
            "ends_on": Field("date", required=False),
            "capacity": Field("int", min_val=1, max_val=10000),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": ["programme_code", "name", "academic_year", "starts_on", "ends_on", "capacity", "is_active"],
    },
    "sections": {
        "table": "section",
        "entity": "section",
        "label": "Section",
        "plural": "sections",
        "display": "name",
        "sort": "name",
        "search": ["name"],
        "filters": {"q", "is_active", "intake_id"},
        "unique": (("intake_id", "name"), "This intake already has a section with this name."),
        "fields": {
            "intake_id": Field("uuid", ref="intake", ref_label="Intake"),
            "name": Field("text", min_len=1, max_len=20),
            "capacity": Field("int", min_val=1, max_val=1000),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": ["programme_code", "intake_name", "name", "capacity", "is_active"],
    },
    "rooms": {
        "table": "room",
        "entity": "room",
        "label": "Room",
        "plural": "rooms",
        "display": "code",
        "sort": "code",
        "search": ["code", "name"],
        "filters": {"q", "is_active", "kind"},
        "unique": (("code",), "A room with this code already exists."),
        "fields": {
            "code": Field("text", min_len=1, max_len=20, upper=True),
            "name": Field("text", min_len=2, max_len=80),
            "capacity": Field("int", min_val=1, max_val=1000),
            "kind": Field("text", required=False, default="classroom", choices=ROOM_KINDS),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": ["code", "name", "capacity", "kind", "is_active"],
    },
    "teachers": {
        "table": "teacher",
        "entity": "teacher",
        "label": "Teacher",
        "plural": "teachers",
        "display": "full_name",
        "sort": "full_name",
        "search": ["employee_code", "full_name", "department"],
        "filters": {"q", "is_active"},
        "unique": (("employee_code",), "A teacher with this employee code already exists."),
        "fields": {
            "employee_code": Field("text", min_len=1, max_len=20, upper=True),
            "full_name": Field("text", min_len=2, max_len=120),
            "email": Field(
                "text", required=False, max_len=254, pattern=EMAIL_PATTERN,
                hint="Use an email like name@example.edu.",
            ),
            "user_id": Field("uuid", required=False, ref="app_user", ref_label="User"),
            "department": Field("text", required=False, max_len=80),
            "weekly_limit_hours": Field("int", required=False, default=18, min_val=1, max_val=40),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": ["employee_code", "full_name", "email", "department", "weekly_limit_hours", "is_active"],
    },
    "courses": {
        "table": "course",
        "entity": "course",
        "label": "Course",
        "plural": "courses",
        "display": "code",
        "sort": "code",
        "search": ["code", "name"],
        "filters": {"q", "is_active", "programme_id"},
        "unique": (("programme_id", "code"), "This programme already has a course with this code."),
        "fields": {
            "programme_id": Field("uuid", ref="programme", ref_label="Programme"),
            "code": Field("text", min_len=2, max_len=20, upper=True),
            "name": Field("text", min_len=2, max_len=120),
            "semester": Field("int", min_val=1, max_val=12),
            "weekly_hours": Field("int", required=False, default=4, min_val=1, max_val=20),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": ["programme_code", "code", "name", "semester", "weekly_hours", "is_active"],
    },
    "fee-structures": {
        "table": "fee_structure",
        "entity": "fee_structure",
        "label": "Fee structure",
        "plural": "fee structures",
        "display": "name",
        "sort": "name",
        "search": ["name"],
        "filters": {"q", "is_active", "programme_id"},
        "unique": (("programme_id", "name"), "This programme already has a fee structure with this name."),
        "extra": ["total_paise", "currency"],
        "fields": {
            "programme_id": Field("uuid", ref="programme", ref_label="Programme"),
            "intake_id": Field("uuid", required=False, ref="intake", ref_label="Intake"),
            "name": Field("text", min_len=2, max_len=120),
            "instalments": Field("instalments"),
            "is_active": Field("bool", required=False, default=True),
        },
        "csv": [
            "programme_code", "name", "intake_name", "instalment_no",
            "label", "amount_rupees", "due_after_days", "is_active",
        ],
    },
}

for _key, _spec in KINDS.items():
    _spec["select"] = [
        "id",
        *_spec["fields"].keys(),
        *_spec.get("extra", []),
        "version",
        "created_at",
        "updated_at",
        "created_by",
        "updated_by",
    ]


def _spec(kind: str) -> dict:
    spec = KINDS.get(kind)
    if spec is None:
        raise AppError(404, "NOT_FOUND", "Unknown master list.")
    return spec


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _value_out(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bool):
        return value
    if isinstance(value, dict):
        return {k: _value_out(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_value_out(v) for v in value]
    return value


def _item_out(spec: dict, row) -> dict:
    return {col: _value_out(row[col]) for col in spec["select"]}


def _db_value(value: Any) -> Any:
    if isinstance(value, list):
        return json.dumps([_value_out(v) for v in value])
    return value


def _uuid_or_404(item_id: str, spec: dict) -> str:
    try:
        return str(UUID(item_id))
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", f"{spec['label']} not found.") from exc


# ---------- validation ----------


def _convert_instalments(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        raise ValueError("Send a list of instalments.")
    if not raw or len(raw) > 12:
        raise ValueError("Add between 1 and 12 instalments.")
    out: list[dict] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Instalment {index} must be an object.")
        label = str(item.get("label") or "").strip()
        if not label or len(label) > 60:
            raise ValueError(f"Instalment {index} needs a label of 1 to 60 characters.")
        amount_raw = item.get("amount_paise")
        if isinstance(amount_raw, bool):
            raise ValueError(f"Instalment {index} needs amount_paise as a whole number.")
        try:
            amount = int(amount_raw)
        except (TypeError, ValueError):
            raise ValueError(f"Instalment {index} needs amount_paise as a whole number.") from None
        if amount <= 0:
            raise ValueError(f"Instalment {index} amount_paise must be more than 0.")
        days_raw = item.get("due_after_days", 0)
        if isinstance(days_raw, bool):
            raise ValueError(f"Instalment {index} due_after_days must be a whole number.")
        try:
            days = int(days_raw)
        except (TypeError, ValueError):
            raise ValueError(f"Instalment {index} due_after_days must be a whole number.") from None
        if days < 0 or days > 3650:
            raise ValueError(f"Instalment {index} due_after_days must be between 0 and 3650.")
        out.append({"sequence": index, "label": label, "amount_paise": amount, "due_after_days": days})
    return out


def _convert(name: str, f: Field, raw: Any) -> Any:
    if f.type == "int":
        if isinstance(raw, bool):
            raise ValueError("Must be a whole number.")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValueError("Must be a whole number.") from None
        if f.min_val is not None and value < f.min_val:
            raise ValueError(f"Must be at least {f.min_val}.")
        if f.max_val is not None and value > f.max_val:
            raise ValueError(f"Must be at most {f.max_val}.")
        return value
    if f.type == "bool":
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("true", "1", "yes", "y"):
            return True
        if text in ("false", "0", "no", "n"):
            return False
        raise ValueError("Must be true or false.")
    if f.type == "date":
        try:
            return date.fromisoformat(str(raw).strip())
        except ValueError:
            raise ValueError("Use a date like 2026-07-01.") from None
    if f.type == "uuid":
        try:
            return str(UUID(str(raw).strip()))
        except ValueError:
            raise ValueError("Not a valid id.") from None
    if f.type == "instalments":
        return _convert_instalments(raw)
    text = str(raw).strip()
    if f.upper:
        text = text.upper()
    if f.min_len is not None and len(text) < f.min_len:
        raise ValueError(f"Use at least {f.min_len} characters.")
    if f.max_len is not None and len(text) > f.max_len:
        raise ValueError(f"Use at most {f.max_len} characters.")
    if f.pattern and not re.match(f.pattern, text):
        raise ValueError(f.hint or "Use the right format.")
    if f.choices and text not in f.choices:
        raise ValueError("Choose one of: " + ", ".join(f.choices) + ".")
    return text


def validate_fields(kind: str, payload: Any, *, partial: bool = False, conn=None) -> dict:
    spec = KINDS[kind]
    fields: dict[str, Field] = spec["fields"]
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})

    errors: dict[str, str] = {}
    clean: dict[str, Any] = {}
    for key in payload:
        if key not in fields:
            errors[key] = "Unknown field."

    for name, f in fields.items():
        present = name in payload
        if partial and not present:
            continue
        raw = payload.get(name)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if f.required:
                errors[name] = "This field cannot be empty." if partial else "This field is required."
            else:
                clean[name] = None if partial else f.default
            continue
        try:
            value = _convert(name, f, raw)
        except ValueError as exc:
            errors[name] = str(exc)
            continue
        if f.ref is not None and conn is not None:
            found = conn.execute(f"SELECT 1 FROM {f.ref} WHERE id = %s", (value,)).fetchone()
            if found is None:
                errors[name] = f"{f.ref_label} not found."
                continue
        clean[name] = value

    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    return clean


def _check_rules(kind: str, values: dict, conn, errors: dict[str, str]) -> None:
    if kind == "intakes":
        starts, ends = values.get("starts_on"), values.get("ends_on")
        if starts and ends and str(ends) <= str(starts):
            errors["ends_on"] = "Must be after the start date."
    if kind == "fee-structures":
        programme, intake = values.get("programme_id"), values.get("intake_id")
        if intake and programme:
            row = conn.execute("SELECT programme_id FROM intake WHERE id = %s", (intake,)).fetchone()
            if row is not None and str(row["programme_id"]) != str(programme):
                errors["intake_id"] = "This intake belongs to another programme."


def _check_unique(kind: str, values: dict, conn, exclude_id: str | None = None) -> None:
    cols, message = KINDS[kind]["unique"]
    if any(values.get(col) is None for col in cols):
        return
    where = " AND ".join(f"{col} = %s" for col in cols)
    args = [values[col] for col in cols]
    if exclude_id:
        where += " AND id <> %s"
        args.append(exclude_id)
    found = conn.execute(f"SELECT 1 FROM {KINDS[kind]['table']} WHERE {where}", args).fetchone()
    if found is not None:
        raise AppError(409, "DUPLICATE", message, fields={cols[-1]: "already used"})


# ---------- rows ----------


def _insert(conn, kind: str, values: dict, user: CurrentUser):
    spec = KINDS[kind]
    data = dict(values)
    if kind == "fee-structures":
        data["total_paise"] = sum(item["amount_paise"] for item in data["instalments"])
        data["currency"] = "INR"
    cols = list(data.keys())
    cols_sql = ", ".join(["organization_id", *cols, "created_by", "updated_by"])
    placeholders = ", ".join(["%s"] * (len(cols) + 3))
    args = (user.organization_id, *(_db_value(data[c]) for c in cols), user.user_id, user.user_id)
    return conn.execute(
        f"INSERT INTO {spec['table']} ({cols_sql}) VALUES ({placeholders}) RETURNING {', '.join(spec['select'])}",
        args,
    ).fetchone()


# ---------- routes ----------


@router.get("/{kind}")
def list_items(
    kind: str, request: Request, user: CurrentUser = Depends(require_permission("masters.read"))
) -> dict:
    spec = _spec(kind)
    page_size, cursor = page_params(request, spec["filters"])
    qp = request.query_params
    where, args = ["1=1"], []

    if "is_active" in spec["filters"] and qp.get("is_active") is not None:
        raw = qp["is_active"].strip().lower()
        if raw not in ("true", "false"):
            raise AppError(
                400, "INVALID_FILTER", "is_active must be true or false.",
                fields={"is_active": "use true or false"},
            )
        where.append("is_active = %s")
        args.append(raw == "true")

    for fk in ("programme_id", "intake_id"):
        if fk in spec["filters"] and qp.get(fk):
            try:
                value = str(UUID(qp[fk]))
            except ValueError as exc:
                raise AppError(
                    400, "INVALID_FILTER", f"{fk} is not a valid id.", fields={fk: "not a valid id"}
                ) from exc
            where.append(f"{fk} = %s")
            args.append(value)

    if "kind" in spec["filters"] and qp.get("kind"):
        value = qp["kind"].strip().lower()
        if value not in ROOM_KINDS:
            raise AppError(
                400, "INVALID_FILTER", "kind must be classroom, lab or seminar.",
                fields={"kind": "choose classroom, lab or seminar"},
            )
        where.append("kind = %s")
        args.append(value)

    q = (qp.get("q") or "").strip()
    if q:
        pattern = f"%{q}%"
        where.append("(" + " OR ".join(f"{c}::text ILIKE %s" for c in spec["search"]) + ")")
        args.extend([pattern] * len(spec["search"]))

    sort_col = spec["sort"]
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append(
            f"(lower({sort_col}::text) > lower(%s)"
            f" OR (lower({sort_col}::text) = lower(%s) AND id > %s::uuid))"
        )
        args.extend([str(key), str(key), last_id])

    sql = (
        f"SELECT {', '.join(spec['select'])} FROM {spec['table']} "
        f"WHERE {' AND '.join(where)} ORDER BY lower({sort_col}::text), id LIMIT %s"
    )
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(sql, (*args, page_size + 1)).fetchall()

    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = None
    if more and rows:
        last = rows[-1]
        next_cursor = encode_cursor(str(last[sort_col]), str(last["id"]))
    return {"items": [_item_out(spec, row) for row in rows], "next_cursor": next_cursor}


@router.get("/{kind}/{item_id}")
def get_item(
    kind: str, item_id: str, user: CurrentUser = Depends(require_permission("masters.read"))
) -> dict:
    spec = _spec(kind)
    item_uuid = _uuid_or_404(item_id, spec)
    with app_connection(user.organization_id) as conn:
        row = conn.execute(
            f"SELECT {', '.join(spec['select'])} FROM {spec['table']} WHERE id = %s", (item_uuid,)
        ).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", f"{spec['label']} not found.")
    return {"item": _item_out(spec, row)}


@router.post("/{kind}", status_code=201)
def create_item(
    kind: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("masters.write")),
) -> dict:
    spec = _spec(kind)
    try:
        with app_connection(user.organization_id) as conn:
            clean = validate_fields(kind, payload, conn=conn)
            errors: dict[str, str] = {}
            _check_rules(kind, clean, conn, errors)
            if errors:
                raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
            _check_unique(kind, clean, conn)
            row = _insert(conn, kind, clean, user)
            write_audit(
                conn,
                organization_id=user.organization_id,
                actor_user_id=user.user_id,
                actor_role=user.role_code,
                action=f"masters.{spec['entity']}.created",
                entity_type=spec["entity"],
                entity_id=row["id"],
                summary=f"Added {spec['label'].lower()} {row[spec['display']]}",
                data={k: _value_out(v) for k, v in clean.items()},
                request_id=_request_id(request),
                ip=_ip(request),
            )
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(409, "DUPLICATE", spec["unique"][1], fields={spec["unique"][0][-1]: "already used"}) from exc
    return {"item": _item_out(spec, row)}


@router.patch("/{kind}/{item_id}")
def update_item(
    kind: str,
    item_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("masters.write")),
) -> dict:
    spec = _spec(kind)
    item_uuid = _uuid_or_404(item_id, spec)
    if not isinstance(payload, dict) or not payload:
        raise AppError(
            422, "VALIDATION_ERROR", "Send at least one field to change.",
            fields={"body": "send the fields to change"},
        )
    expected = parse_if_match(request)
    try:
        with app_connection(user.organization_id) as conn:
            row = conn.execute(
                f"SELECT {', '.join(spec['select'])} FROM {spec['table']} WHERE id = %s FOR UPDATE",
                (item_uuid,),
            ).fetchone()
            if row is None:
                raise AppError(404, "NOT_FOUND", f"{spec['label']} not found.")
            check_version(expected, row["version"], entity=spec["label"])
            clean = validate_fields(kind, payload, partial=True, conn=conn)
            if not clean:
                raise AppError(
                    422, "VALIDATION_ERROR", "Send at least one field to change.",
                    fields={"body": "no known fields"},
                )
            merged = {name: row[name] for name in spec["fields"]} | clean
            errors: dict[str, str] = {}
            _check_rules(kind, merged, conn, errors)
            if errors:
                raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
            _check_unique(kind, merged, conn, exclude_id=item_uuid)
            values = dict(clean)
            if kind == "fee-structures" and "instalments" in values:
                values["total_paise"] = sum(item["amount_paise"] for item in values["instalments"])
            sets = [f"{col} = %s" for col in values] + ["version = version + 1", "updated_by = %s"]
            args = [*(_db_value(v) for v in values.values()), user.user_id, item_uuid]
            new_row = conn.execute(
                f"UPDATE {spec['table']} SET {', '.join(sets)} WHERE id = %s "
                f"RETURNING {', '.join(spec['select'])}",
                args,
            ).fetchone()
            write_audit(
                conn,
                organization_id=user.organization_id,
                actor_user_id=user.user_id,
                actor_role=user.role_code,
                action=f"masters.{spec['entity']}.updated",
                entity_type=spec["entity"],
                entity_id=new_row["id"],
                summary=f"Changed {spec['label'].lower()} {new_row[spec['display']]} ({', '.join(clean.keys())})",
                data={"changed": {k: _value_out(v) for k, v in clean.items()}},
                request_id=_request_id(request),
                ip=_ip(request),
            )
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(409, "DUPLICATE", spec["unique"][1], fields={spec["unique"][0][-1]: "already used"}) from exc
    return {"item": _item_out(spec, new_row)}


# ---------- CSV import ----------


def _find_programme(conn, code: str) -> str | None:
    row = conn.execute("SELECT id FROM programme WHERE code = %s", ((code or "").strip(),)).fetchone()
    return str(row["id"]) if row else None


def _find_intake(conn, programme_id: str, name: str) -> str | None:
    rows = conn.execute("SELECT id, programme_id FROM intake WHERE lower(name) = lower(%s)", (name,)).fetchall()
    for row in rows:
        if str(row["programme_id"]) == str(programme_id):
            return str(row["id"])
    return None


def _csv_payloads(
    kind: str, rows: list[dict], conn, errors: dict[str, str]
) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []

    if kind == "fee-structures":
        # Each group of rows with the same programme_code + name is one fee structure.
        groups: dict[tuple[str, str], dict] = {}
        order: list[tuple[str, str]] = []
        for index, r in enumerate(rows, start=2):
            label = f"row {index}"
            pcode = (r.get("programme_code") or "").strip()
            name = (r.get("name") or "").strip()
            if not pcode or not name:
                errors[f"{label}: programme_code/name"] = (
                    "Each row needs a programme code and a fee structure name."
                )
                continue
            key = (pcode.upper(), name)
            if key not in groups:
                groups[key] = {
                    "programme_code": pcode,
                    "name": name,
                    "intake_name": (r.get("intake_name") or "").strip(),
                    "is_active": r.get("is_active") or "true",
                    "raw_instalments": [],
                    "first_row": label,
                }
                order.append(key)
            g = groups[key]
            raw_no = r.get("instalment_no")
            try:
                number = int(raw_no) if raw_no not in (None, "") else len(g["raw_instalments"]) + 1
            except ValueError:
                errors[f"{label}: instalment_no"] = "Must be a whole number."
                continue
            g["raw_instalments"].append(
                {
                    "no": number,
                    "label": r.get("label") or "",
                    "amount_rupees": r.get("amount_rupees") or "",
                    "due_after_days": r.get("due_after_days") or "0",
                    "row": label,
                }
            )

        for key in order:
            g = groups[key]
            label = g["first_row"]
            payload: dict[str, Any] = {"name": g["name"], "is_active": g["is_active"]}
            programme_id = _find_programme(conn, g["programme_code"])
            if programme_id is None:
                errors[f"{label}: programme_code"] = f"No programme with code {g['programme_code']}."
                continue
            payload["programme_id"] = programme_id
            if g["intake_name"]:
                intake_id = _find_intake(conn, programme_id, g["intake_name"])
                if intake_id is None:
                    errors[f"{label}: intake_name"] = (
                        f"No intake named {g['intake_name']} for this programme."
                    )
                    continue
                payload["intake_id"] = intake_id
            instalments: list[dict] = []
            bad = False
            for raw_inst in sorted(g["raw_instalments"], key=lambda x: x["no"]):
                try:
                    rupees = Decimal(str(raw_inst["amount_rupees"]).replace(",", "").replace("₹", "").strip())
                    paise = rupees * 100
                except InvalidOperation:
                    errors[f"{raw_inst['row']}: amount_rupees"] = "Use a number like 28600."
                    bad = True
                    continue
                if paise != paise.to_integral_value() or paise <= 0:
                    errors[f"{raw_inst['row']}: amount_rupees"] = (
                        "Use a positive number of rupees with at most 2 decimals."
                    )
                    bad = True
                    continue
                instalments.append(
                    {
                        "label": raw_inst["label"],
                        "amount_paise": int(paise),
                        "due_after_days": raw_inst["due_after_days"],
                    }
                )
            if bad:
                continue
            payload["instalments"] = instalments
            out.append((label, payload))
        return out

    fields = KINDS[kind]["fields"]
    for index, r in enumerate(rows, start=2):
        label = f"row {index}"
        payload = {k: v for k, v in r.items() if k in fields}

        if kind == "intakes":
            programme_id = _find_programme(conn, r.get("programme_code") or "")
            if programme_id is None:
                errors[f"{label}: programme_code"] = f"No programme with code {r.get('programme_code', '')}."
                continue
            payload["programme_id"] = programme_id
        elif kind == "courses":
            programme_id = _find_programme(conn, r.get("programme_code") or "")
            if programme_id is None:
                errors[f"{label}: programme_code"] = f"No programme with code {r.get('programme_code', '')}."
                continue
            payload["programme_id"] = programme_id
        elif kind == "sections":
            programme_id = _find_programme(conn, r.get("programme_code") or "")
            intake_id = None
            if programme_id is not None and (r.get("intake_name") or "").strip():
                intake_id = _find_intake(conn, programme_id, (r.get("intake_name") or "").strip())
            if intake_id is None:
                errors[f"{label}: intake_name"] = "No intake with this programme code and name."
                continue
            payload = {
                "intake_id": intake_id,
                "name": r.get("name") or "",
                "capacity": r.get("capacity") or "",
                "is_active": r.get("is_active") or "true",
            }
        out.append((label, payload))
    return out


@router.post("/{kind}/import")
async def import_items(
    kind: str, request: Request, user: CurrentUser = Depends(require_permission("masters.write"))
) -> dict:
    spec = _spec(kind)
    raw = (await request.body()).decode("utf-8-sig", errors="replace")
    if not raw.strip():
        raise AppError(422, "VALIDATION_ERROR", "The file is empty.", fields={"file": "empty"})

    reader = csv.DictReader(io.StringIO(raw))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    if not headers:
        raise AppError(
            422, "VALIDATION_ERROR", "The file has no header row.", fields={"file": "no header row"}
        )
    unknown = [h for h in headers if h not in spec["csv"]]
    if unknown:
        raise AppError(
            422, "VALIDATION_ERROR", "The file has unknown columns.",
            fields={h: "unknown column" for h in unknown},
        )
    rows_in = [
        {(k or "").strip(): (v.strip() if isinstance(v, str) else (v or "")) for k, v in r.items()}
        for r in reader
    ]
    rows_in = [r for r in rows_in if any(str(v).strip() for v in r.values())]
    if not rows_in:
        raise AppError(422, "VALIDATION_ERROR", "The file has no rows.", fields={"file": "no rows"})

    errors: dict[str, str] = {}
    with app_connection(user.organization_id) as conn:
        payloads = _csv_payloads(kind, rows_in, conn, errors)
        uniq_cols = spec["unique"][0]
        seen: set[tuple] = set()
        cleaned: list[tuple[str, dict]] = []
        for label, payload in payloads:
            try:
                clean = validate_fields(kind, payload, conn=conn)
                row_errors: dict[str, str] = {}
                _check_rules(kind, clean, conn, row_errors)
                if row_errors:
                    raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=row_errors)
                _check_unique(kind, clean, conn)
            except AppError as exc:
                if exc.code in ("VALIDATION_ERROR", "DUPLICATE"):
                    for field_name, msg in (exc.fields or {"row": exc.message}).items():
                        errors[f"{label}: {field_name}"] = msg if exc.code == "VALIDATION_ERROR" else exc.message
                    continue
                raise
            file_key = tuple(str(clean.get(c)) for c in uniq_cols)
            if file_key in seen:
                errors[f"{label}: {uniq_cols[-1]}"] = spec["unique"][1]
                continue
            seen.add(file_key)
            cleaned.append((label, clean))

        if errors:
            raise AppError(
                422, "IMPORT_FAILED",
                f"The file has {len(errors)} problem(s). Nothing was imported.",
                fields=errors,
            )

        for _, clean in cleaned:
            _insert(conn, kind, clean, user)
        write_audit(
            conn,
            organization_id=user.organization_id,
            actor_user_id=user.user_id,
            actor_role=user.role_code,
            action=f"masters.{spec['entity']}.imported",
            entity_type=spec["entity"],
            summary=f"Imported {len(cleaned)} {spec['plural']} from CSV",
            data={"count": len(cleaned)},
            request_id=_request_id(request),
            ip=_ip(request),
        )
    return {"imported": len(cleaned)}
