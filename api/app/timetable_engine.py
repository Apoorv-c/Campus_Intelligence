"""TimeTable AI engine (PRD 3.4, 6.2, 12.5).

Pure functions with no database access:

- check_hard_rules(meetings, snapshot): separate hard rule checker. It returns
  one entry per clash with a stable id, a reason and a fix hint.
- soft_penalty(meetings, snapshot, reference): soft rule
  5 x changed meeting + 3 x teacher run over 3 hours + 2 x student gap hour.
- capacity_check(planned, rooms): quick check before generate (AC3). Stop
  before the algorithm when the needed seats are more than the room has.
- room_size_error(...): plain sentence with the numbers.
- generate_schedule(...): sort by difficulty, place with the lowest penalty,
  backtracking with a step cap and a 60 s time limit. Locked meetings stay.
- propose_repair(...): repair the selected conflicts. A whole-section lab
  that is too large is split into two groups (AC2: B1/B2 of 17, 0 conflicts,
  at most 2 changed meetings). Other conflicts move to a valid cell.

A meeting is a plain dict:
    id, section_id, course_id, teacher_id, room_id, slot_id, slot_ids,
    kind (theory|lab), room_kind (classroom|lab|seminar), duration_hours,
    group_label (None for the whole section), students, locked
A snapshot is a plain dict:
    slots {id: slot}, rooms {id: room}, teachers {id: teacher},
    sections {id: section}, slot_grid {(day, period): slot_id},
    reference [published meeting dicts] (optional)
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from typing import Any

STEP_CAP = 50_000
TIME_LIMIT_SECONDS = 60

ROOM_FIT = {
    "lab": {"lab"},
    "classroom": {"classroom", "seminar"},
    "seminar": {"seminar"},
}
KIND_LABELS = {"lab": "Laboratory", "classroom": "Classroom", "seminar": "Seminar"}
KIND_ORDER = ("lab", "classroom", "seminar")


def room_fits_kind(room_kind: str, room_type: str) -> bool:
    return room_type in ROOM_FIT.get(room_kind, {room_kind})


def group_key(meeting: dict) -> str:
    return meeting.get("group_label") or "*"


def section_label(snapshot: dict, section_id: str) -> str:
    sec = snapshot["sections"].get(section_id) or {}
    name = str(sec.get("name") or "?")
    return f"Section {name}"


def slot_label(snapshot: dict, slot_id: str) -> str:
    slot = snapshot["slots"].get(slot_id) or {}
    start = str(slot.get("start_time") or "")[:5]
    return f"{slot.get('day_name', '')} {start}".strip()


# ---------- hard rules ----------


def check_hard_rules(meetings: list[dict], snapshot: dict) -> list[dict]:
    """Return the hard conflicts of a timetable version. Separate pure function."""
    slots = snapshot["slots"]
    rooms = snapshot["rooms"]
    teachers = snapshot["teachers"]
    conflicts: dict[str, dict] = {}

    def add(cid: str, code: str, meeting_ids: list[str], message: str, fix: str, meeting_id: str | None = None) -> None:
        if cid not in conflicts:
            conflicts[cid] = {
                "id": cid,
                "code": code,
                "severity": "hard",
                "meeting_ids": list(dict.fromkeys(str(m) for m in meeting_ids)),
                "meeting_id": str(meeting_id) if meeting_id is not None else None,
                "message": message,
                "fix": fix,
            }

    teacher_slots: dict[tuple[str, str], list[str]] = defaultdict(list)
    room_slots: dict[tuple[str, str], list[str]] = defaultdict(list)
    section_slots: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    teacher_hours: dict[str, int] = defaultdict(int)

    for m in meetings:
        mid = str(m.get("id"))
        room = rooms.get(m["room_id"]) or {}
        teacher = teachers.get(m["teacher_id"]) or {}
        sec_name = section_label(snapshot, m["section_id"])
        duration = int(m.get("duration_hours", 1))
        student_count = int(m.get("students", 0))
        capacity = int(room.get("capacity", 0))
        room_name = room.get("name") or room.get("code") or "Room"

        if student_count > capacity:
            add(
                f"ROOM_CAPACITY:{mid}",
                "ROOM_CAPACITY",
                [mid],
                f"{sec_name} has {student_count} students. {room_name} has {capacity} seats.",
                "Split the group or use a larger room.",
                meeting_id=mid,
            )
        if not room_fits_kind(m.get("room_kind", "classroom"), room.get("kind", "")):
            add(
                f"ROOM_TYPE:{mid}",
                "ROOM_TYPE",
                [mid],
                f"{room_name} is not a {KIND_LABELS.get(m.get('room_kind', 'classroom'), 'room').lower()} room.",
                "Pick a room of the right kind.",
                meeting_id=mid,
            )
        if "qualified_course_ids" in teacher and m["course_id"] not in set(teacher["qualified_course_ids"]):
            add(
                f"TEACHER_NOT_QUALIFIED:{mid}",
                "TEACHER_NOT_QUALIFIED",
                [mid],
                f"{teacher.get('name', 'The teacher')} is not qualified for this course.",
                "Assign a qualified teacher.",
                meeting_id=mid,
            )

        slot_ids = list(m.get("slot_ids") or [m["slot_id"]])
        # Span rule: same day, back-to-back periods, no lunch gap inside.
        periods = []
        days = set()
        for sid in slot_ids:
            slot = slots.get(sid)
            if slot is None:
                periods = []
                break
            days.add(slot["day_of_week"])
            periods.append(int(slot["period"]))
        valid_span = (
            len(slot_ids) == duration
            and len(days) == 1
            and periods == list(range(min(periods), min(periods) + len(periods)))
            and (duration != 2 or min(periods) in (1, 2, 4, 5))
        ) if periods else False
        if not valid_span:
            add(
                f"SLOT_SPAN:{mid}",
                "SLOT_SPAN",
                [mid],
                "This meeting does not fit in its slot. Two-hour meetings start at period 1, 2, 4 or 5.",
                "Move the meeting to a valid slot.",
                meeting_id=mid,
            )

        for sid in slot_ids:
            slot = slots.get(sid) or {}
            for entry in teacher.get("unavailable") or []:
                day = str(entry.get("day") or "")
                start = str(entry.get("from") or "")[:5]
                end = str(entry.get("to") or "")[:5]
                slot_start = str(slot.get("start_time") or "")[:5]
                slot_end = str(slot.get("end_time") or "")[:5]
                if day == slot.get("day_name") and slot_start < end and slot_end > start:
                    add(
                        f"TEACHER_UNAVAILABLE:{mid}",
                        "TEACHER_UNAVAILABLE",
                        [mid],
                        f"{teacher.get('name', 'The teacher')} is not available on {slot_label(snapshot, sid)}.",
                        "Move the meeting to another slot.",
                        meeting_id=mid,
                    )
            teacher_slots[(m["teacher_id"], sid)].append(mid)
            room_slots[(m["room_id"], sid)].append(mid)
            section_slots[(m["section_id"], sid)].append((mid, group_key(m)))
        teacher_hours[m["teacher_id"]] += duration

    for (tid, sid), mids in teacher_slots.items():
        if len(mids) > 1:
            teacher = teachers.get(tid) or {}
            add(
                f"TEACHER_CLASH:{tid}:{sid}",
                "TEACHER_CLASH",
                mids,
                f"{teacher.get('name', 'The teacher')} has two meetings at {slot_label(snapshot, sid)}.",
                "Move one meeting to another slot.",
            )
    for (rid, sid), mids in room_slots.items():
        if len(mids) > 1:
            room = rooms.get(rid) or {}
            add(
                f"ROOM_CLASH:{rid}:{sid}",
                "ROOM_CLASH",
                mids,
                f"{room.get('name', 'The room')} is booked twice at {slot_label(snapshot, sid)}.",
                "Move one meeting to another room or slot.",
            )
    for (section_id, sid), entries in section_slots.items():
        involved: list[str] = []
        entries = list(dict.fromkeys(entries))
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                (mid_a, key_a), (mid_b, key_b) = entries[i], entries[j]
                if key_a == "*" or key_b == "*" or key_a == key_b:
                    involved += [mid_a, mid_b]
        if involved:
            add(
                f"SECTION_CLASH:{section_id}:{sid}",
                "SECTION_CLASH",
                involved,
                f"{section_label(snapshot, section_id)} has two meetings at {slot_label(snapshot, sid)}.",
                "Move one meeting to another slot.",
            )
    for tid, hours in teacher_hours.items():
        teacher = teachers.get(tid) or {}
        limit = int(teacher.get("weekly_limit_hours", 0)) + int(teacher.get("extra_hours", 0))
        duties = int(teacher.get("other_duties_hours", 0))
        total = hours + duties
        if limit > 0 and total > limit:
            add(
                f"TEACHER_LOAD:{tid}",
                "TEACHER_LOAD",
                [str(mid) for mid, tid2 in ((m["id"], m["teacher_id"]) for m in meetings) if tid2 == tid],
                f"{teacher.get('name', 'The teacher')} has {total} hours this week. The limit is {limit}.",
                "Move a meeting to another teacher or approve extra hours.",
            )
    return [conflicts[key] for key in sorted(conflicts)]


# ---------- soft rule ----------


def _reference_map(reference: list[dict] | None) -> dict[tuple, dict]:
    out: dict[tuple, dict] = {}
    for m in reference or []:
        key = (
            m["section_id"],
            m["course_id"],
            group_key(m),
            m.get("kind", "theory"),
            int(m.get("duration_hours", 1)),
        )
        out[key] = {
            "slot_ids": sorted(m.get("slot_ids") or [m["slot_id"]]),
            "room_id": m["room_id"],
            "teacher_id": m["teacher_id"],
        }
    return out


def soft_penalty(meetings: list[dict], snapshot: dict, reference: list[dict] | None = None) -> dict:
    """Soft rule: 5 x changed meeting + 3 x long run + 2 x student gap hour."""
    ref = _reference_map(reference if reference is not None else snapshot.get("reference"))
    changed = 0
    for m in meetings:
        key = (m["section_id"], m["course_id"], group_key(m), m.get("kind", "theory"), int(m.get("duration_hours", 1)))
        match = ref.get(key)
        if match is None:
            continue
        if (
            sorted(m.get("slot_ids") or [m["slot_id"]]) != match["slot_ids"]
            or m["room_id"] != match["room_id"]
            or m["teacher_id"] != match["teacher_id"]
        ):
            changed += 1

    slots = snapshot["slots"]
    teacher_day: dict[tuple[str, int], set[int]] = defaultdict(set)
    section_day: dict[tuple[str, int], set[int]] = defaultdict(set)
    for m in meetings:
        for sid in m.get("slot_ids") or [m["slot_id"]]:
            slot = slots.get(sid) or {}
            day = int(slot.get("day_of_week", 0))
            period = int(slot.get("period", 0))
            teacher_day[(m["teacher_id"], day)].add(period)
            section_day[(m["section_id"], day)].add(period)

    long_runs = 0
    for periods in teacher_day.values():
        run = 0
        prev = None
        for p in sorted(periods):
            run = run + 1 if prev is not None and p == prev + 1 else 1
            prev = p
            if run > 3:
                long_runs += 1

    gap_hours = 0
    for periods in section_day.values():
        if len(periods) >= 2:
            gap_hours += max(periods) - min(periods) + 1 - len(periods)

    total = 5 * changed + 3 * long_runs + 2 * gap_hours
    return {
        "total": total,
        "breakdown": {
            "changed_meetings": changed,
            "long_runs": long_runs,
            "student_gap_hours": gap_hours,
            "preferences": 0,
        },
        "rule": "5 x changed meeting + 3 x teacher run over 3 hours + 2 x student gap hour",
    }


# ---------- quick capacity check (AC3) ----------


def largest_room(rooms: list[dict] | dict, room_kind: str) -> dict | None:
    pool = list(rooms.values()) if isinstance(rooms, dict) else list(rooms)
    fits = [r for r in pool if room_fits_kind(room_kind, r.get("kind", ""))]
    if not fits:
        return None
    return sorted(fits, key=lambda r: (int(r["capacity"]), str(r.get("code", ""))))[-1]


def capacity_check(planned: list[dict], rooms: list[dict] | dict) -> dict | None:
    """Stop before the algorithm when a meeting needs more seats than any room has."""
    for room_kind in KIND_ORDER:
        group = [m for m in planned if m.get("room_kind") == room_kind]
        if not group:
            continue
        needed = max(int(m.get("students", 0)) for m in group)
        best = largest_room(rooms, room_kind)
        available = int(best["capacity"]) if best else 0
        if needed > available:
            label = KIND_LABELS.get(room_kind, room_kind.title())
            return {
                "code": "NOT_SOLVABLE",
                "kind": room_kind,
                "needed": needed,
                "available": available,
                "message": f"{label} hours needed: {needed}. Available: {available}.",
                "fields": {f"rooms.{room_kind}": f"{needed - available} hours short"},
            }
    return None


def room_size_error(snapshot: dict, section_id: str, students: int, room_kind: str) -> str:
    best = largest_room(snapshot["rooms"], room_kind)
    seats = int(best["capacity"]) if best else 0
    label = KIND_LABELS.get(room_kind, "room").lower()
    return f"{section_label(snapshot, section_id)} has {students} students. The largest {label} has {seats} seats."


# ---------- generate ----------


def _slot_grid(snapshot: dict) -> dict[tuple[int, int], str]:
    if snapshot.get("slot_grid"):
        return snapshot["slot_grid"]
    return {(int(s["day_of_week"]), int(s["period"])): sid for sid, s in snapshot["slots"].items()}


def valid_starts(duration: int) -> tuple[int, ...]:
    return (1, 2, 4, 5) if duration == 2 else (1, 2, 3, 4, 5, 6)


def _teacher_allowed(teacher: dict, extra_hours: int = 0) -> int:
    return int(teacher.get("weekly_limit_hours", 0)) + extra_hours


def _unavailable_hit(teacher: dict, slot: dict) -> bool:
    for entry in teacher.get("unavailable") or []:
        if str(entry.get("day") or "") != slot.get("day_name"):
            continue
        start = str(entry.get("from") or "")[:5]
        end = str(entry.get("to") or "")[:5]
        slot_start = str(slot.get("start_time") or "")[:5]
        slot_end = str(slot.get("end_time") or "")[:5]
        if slot_start < end and slot_end > start:
            return True
    return False


def _qualification_ok(snapshot: dict, teacher_id: str, course_id: str) -> bool:
    teacher = snapshot["teachers"].get(teacher_id) or {}
    if "qualified_course_ids" not in teacher:
        return True
    return course_id in set(teacher["qualified_course_ids"])


def _find_cell(work: list[dict], item: dict, snapshot: dict) -> tuple[str, list[str]] | None:
    """First valid cell for a meeting (no clash, room kind and seats, teacher free)."""
    rooms = sorted(
        snapshot["rooms"].values(),
        key=lambda r: (int(r["capacity"]), str(r.get("code", ""))),
    )
    grid = _slot_grid(snapshot)
    duration = int(item.get("duration_hours", 1))
    for day in range(1, 6):
        for start in valid_starts(duration):
            slot_ids = [grid.get((day, start + k)) for k in range(duration)]
            if any(sid is None for sid in slot_ids):
                continue
            slot_ids = [str(sid) for sid in slot_ids]
            slot_objs = [snapshot["slots"][sid] for sid in slot_ids]
            teacher = snapshot["teachers"].get(item["teacher_id"]) or {}
            if any(_unavailable_hit(teacher, s) for s in slot_objs):
                continue
            if not _qualification_ok(snapshot, item["teacher_id"], item["course_id"]):
                continue
            for room in rooms:
                if not room_fits_kind(item.get("room_kind", "classroom"), room.get("kind", "")):
                    continue
                if int(room["capacity"]) < int(item.get("students", 0)):
                    continue
                if _clashes(work, item, room["id"], slot_ids):
                    continue
                return room["id"], slot_ids
    return None


def _clashes(work: list[dict], item: dict, room_id: str, slot_ids: list[str]) -> bool:
    key = group_key(item)
    slot_set = set(slot_ids)
    for m in work:
        m_slots = set(m.get("slot_ids") or [m["slot_id"]])
        if not (slot_set & m_slots):
            continue
        if m["teacher_id"] == item["teacher_id"]:
            return True
        if m["room_id"] == room_id:
            return True
        if m["section_id"] == item["section_id"]:
            other = group_key(m)
            if key == "*" or other == "*" or key == other:
                return True
    return False


def generate_schedule(
    planned: list[dict],
    snapshot: dict,
    locked: list[dict] | None = None,
    *,
    reference: list[dict] | None = None,
    step_cap: int = STEP_CAP,
    time_limit: float = TIME_LIMIT_SECONDS,
) -> dict:
    """Sort by difficulty, place with the lowest penalty, backtrack with limits."""
    slots = snapshot["slots"]
    teachers = snapshot["teachers"]
    rooms = snapshot["rooms"]
    grid = _slot_grid(snapshot)
    ref = _reference_map(reference if reference is not None else snapshot.get("reference"))

    placed: list[dict] = []
    teacher_hours: dict[str, int] = defaultdict(int)
    teacher_used: set[tuple[str, str]] = set()
    room_used: set[tuple[str, str]] = set()
    section_use: dict[tuple[str, str], set[str]] = defaultdict(set)
    teacher_day: dict[tuple[str, int], set[int]] = defaultdict(set)
    section_day: dict[tuple[str, int], set[int]] = defaultdict(set)
    teacher_day_count: dict[tuple[str, int], dict[int, int]] = defaultdict(lambda: defaultdict(int))

    def add_placed(m: dict) -> None:
        placed.append(m)
        m_slots = m.get("slot_ids") or [m["slot_id"]]
        teacher_hours[m["teacher_id"]] += int(m.get("duration_hours", 1))
        for sid in m_slots:
            slot = slots[sid]
            teacher_used.add((m["teacher_id"], sid))
            room_used.add((m["room_id"], sid))
            section_use[(m["section_id"], sid)].add(group_key(m))
            teacher_day[(m["teacher_id"], int(slot["day_of_week"]))].add(int(slot["period"]))
            section_day[(m["section_id"], int(slot["day_of_week"]))].add(int(slot["period"]))
            teacher_day_count[(m["teacher_id"], int(slot["day_of_week"]))][int(slot["period"])] += 1

    def remove_placed(m: dict) -> None:
        placed.remove(m)
        m_slots = m.get("slot_ids") or [m["slot_id"]]
        teacher_hours[m["teacher_id"]] -= int(m.get("duration_hours", 1))
        for sid in m_slots:
            slot = slots[sid]
            teacher_used.discard((m["teacher_id"], sid))
            room_used.discard((m["room_id"], sid))
            section_use[(m["section_id"], sid)].discard(group_key(m))
            day = int(slot["day_of_week"])
            period = int(slot["period"])
            teacher_day[(m["teacher_id"], day)].discard(period)
            section_day[(m["section_id"], day)].discard(period)
            teacher_day_count[(m["teacher_id"], day)][period] -= 1

    for m in locked or []:
        add_placed(dict(m, locked=True))

    # Sort by difficulty: fewest fitting rooms, fewest qualified teachers, largest group.
    def difficulty(item: dict) -> tuple:
        fit_rooms = [
            r for r in rooms.values()
            if room_fits_kind(item.get("room_kind", "classroom"), r.get("kind", ""))
            and int(r["capacity"]) >= int(item.get("students", 0))
        ]
        qualified = [
            t for tid, t in teachers.items()
            if _qualification_ok(snapshot, tid, item["course_id"]) and t.get("is_active", True)
        ]
        return (
            len(fit_rooms),
            len(qualified),
            -int(item.get("students", 0)),
            -int(item.get("duration_hours", 1)),
            str(item.get("section_id")),
            str(item.get("course_id")),
            str(item.get("group_label") or ""),
        )

    items = sorted(planned, key=difficulty)

    def candidates(item: dict) -> list[dict]:
        duration = int(item.get("duration_hours", 1))
        teacher = teachers.get(item["teacher_id"]) or {}
        fit_kind = [
            r for r in rooms.values()
            if room_fits_kind(item.get("room_kind", "classroom"), r.get("kind", ""))
        ]
        if not fit_kind:
            return []
        ok = [r for r in fit_kind if int(r["capacity"]) >= int(item.get("students", 0))]
        room_pool = ok if ok else [sorted(fit_kind, key=lambda r: (int(r["capacity"]), str(r.get("code", ""))))[-1]]
        room_pool = sorted(room_pool, key=lambda r: (int(r["capacity"]), str(r.get("code", ""))))
        if not _qualification_ok(snapshot, item["teacher_id"], item["course_id"]):
            return []
        limit = _teacher_allowed(teacher, int(teacher.get("extra_hours", 0)))
        duties = int(teacher.get("other_duties_hours", 0))
        if limit > 0 and teacher_hours[item["teacher_id"]] + duration + duties > limit:
            return []
        key = group_key(item)
        ref_key = (item["section_id"], item["course_id"], key, item.get("kind", "theory"), duration)
        ref_match = ref.get(ref_key)
        out: list[dict] = []
        for day in range(1, 6):
            for start in valid_starts(duration):
                slot_ids = [grid.get((day, start + k)) for k in range(duration)]
                if any(sid is None for sid in slot_ids):
                    continue
                slot_ids = [str(sid) for sid in slot_ids]
                slot_objs = [slots[sid] for sid in slot_ids]
                if any(_unavailable_hit(teacher, s) for s in slot_objs):
                    continue
                section_clash = False
                for sid in slot_ids:
                    if (item["teacher_id"], sid) in teacher_used:
                        section_clash = True
                        break
                    existing = section_use.get((item["section_id"], sid)) or set()
                    if existing and (key == "*" or "*" in existing or key in existing):
                        section_clash = True
                        break
                if section_clash:
                    continue
                for room in room_pool:
                    if any((room["id"], sid) in room_used for sid in slot_ids):
                        continue
                    score = 0
                    if ref_match is not None:
                        if sorted(slot_ids) != ref_match["slot_ids"] or room["id"] != ref_match["room_id"]:
                            score += 5
                    # long run penalty for the teacher
                    periods = sorted(teacher_day[(item["teacher_id"], day)] | {int(s["period"]) for s in slot_objs})
                    run = 0
                    prev = None
                    extra_runs = 0
                    for p in periods:
                        run = run + 1 if prev is not None and p == prev + 1 else 1
                        prev = p
                        if run > 3:
                            extra_runs += 1
                    existing_runs = 0
                    run = 0
                    prev = None
                    for p in sorted(teacher_day[(item["teacher_id"], day)]):
                        run = run + 1 if prev is not None and p == prev + 1 else 1
                        prev = p
                        if run > 3:
                            existing_runs += 1
                    score += 3 * (extra_runs - existing_runs)
                    # student gap penalty for the section
                    sec_periods = sorted(section_day[(item["section_id"], day)] | {int(s["period"]) for s in slot_objs})
                    gaps_after = max(sec_periods) - min(sec_periods) + 1 - len(sec_periods)
                    old = sorted(section_day[(item["section_id"], day)])
                    gaps_before = (max(old) - min(old) + 1 - len(old)) if old else 0
                    score += 2 * max(0, gaps_after - gaps_before)
                    out.append({"room_id": room["id"], "slot_ids": slot_ids, "score": score, "day": day, "period": start})
        out.sort(key=lambda c: (c["score"], c["day"], c["period"], str(rooms[c["room_id"]].get("code", ""))))
        return out

    steps = 0
    deadline = time.monotonic() + time_limit
    stopped = False

    def place(index: int) -> bool:
        nonlocal steps, stopped
        if index == len(items):
            return True
        item = items[index]
        for cand in candidates(item):
            if steps >= step_cap or time.monotonic() > deadline:
                stopped = True
                return False
            steps += 1
            meeting = {
                "key": item.get("key"),
                "section_id": item["section_id"],
                "course_id": item["course_id"],
                "teacher_id": item["teacher_id"],
                "room_id": cand["room_id"],
                "slot_id": cand["slot_ids"][0],
                "slot_ids": cand["slot_ids"],
                "kind": item.get("kind", "theory"),
                "room_kind": item.get("room_kind", "classroom"),
                "duration_hours": int(item.get("duration_hours", 1)),
                "group_label": item.get("group_label"),
                "students": int(item.get("students", 0)),
                "locked": False,
            }
            add_placed(meeting)
            if place(index + 1):
                return True
            remove_placed(meeting)
            if stopped:
                return False
        return False

    solved = place(0)

    if not solved:
        # Best partial result: keep locked meetings, place what can be placed.
        placed.clear()
        teacher_hours.clear()
        teacher_used.clear()
        room_used.clear()
        section_use.clear()
        teacher_day.clear()
        section_day.clear()
        teacher_day_count.clear()
        for m in locked or []:
            add_placed(dict(m, locked=True))
        unplaced: list[dict] = []
        for item in items:
            cands = candidates(item)
            if not cands:
                unplaced.append(
                    {
                        "section_id": item["section_id"],
                        "course_id": item["course_id"],
                        "teacher_id": item["teacher_id"],
                        "group_label": item.get("group_label"),
                        "kind": item.get("kind", "theory"),
                        "room_kind": item.get("room_kind", "classroom"),
                        "duration_hours": int(item.get("duration_hours", 1)),
                        "students": int(item.get("students", 0)),
                    }
                )
                continue
            cand = cands[0]
            add_placed(
                {
                    "key": item.get("key"),
                    "section_id": item["section_id"],
                    "course_id": item["course_id"],
                    "teacher_id": item["teacher_id"],
                    "room_id": cand["room_id"],
                    "slot_id": cand["slot_ids"][0],
                    "slot_ids": cand["slot_ids"],
                    "kind": item.get("kind", "theory"),
                    "room_kind": item.get("room_kind", "classroom"),
                    "duration_hours": int(item.get("duration_hours", 1)),
                    "group_label": item.get("group_label"),
                    "students": int(item.get("students", 0)),
                    "locked": False,
                }
            )
    else:
        unplaced = []

    return {
        "meetings": placed,
        "unplaced": unplaced,
        "planned_count": len(items),
        "placed_count": len([m for m in placed if not m.get("locked")]) + len([m for m in placed if m.get("locked")]),
        "steps": steps,
        "stopped": stopped,
        "complete": solved and not unplaced,
    }


# ---------- repair ----------


def _loads(work: list[dict], snapshot: dict) -> dict[str, int]:
    hours: dict[str, int] = defaultdict(int)
    for m in work:
        hours[m["teacher_id"]] += int(m.get("duration_hours", 1))
    return hours


def propose_repair(
    meetings: list[dict],
    snapshot: dict,
    conflict_ids: list[str],
    *,
    allow_split: bool = True,
    max_changes: int | None = None,
    time_limit: float = TIME_LIMIT_SECONDS,
) -> dict:
    """Repair the selected conflicts. Returns ok True with new meetings or ok False."""
    del time_limit  # pure functions are fast; kept for the same signature as generate
    conflicts = check_hard_rules(meetings, snapshot)
    by_id = {c["id"]: c for c in conflicts}
    missing: dict[str, str] = {}
    target_ids: list[str] = []
    codes_by_meeting: dict[str, set[str]] = defaultdict(set)
    for cid in conflict_ids:
        conflict = by_id.get(cid)
        if conflict is None:
            missing[cid] = "This conflict is not in the version."
            continue
        for mid in conflict["meeting_ids"]:
            codes_by_meeting[mid].add(conflict["code"])
            if mid not in target_ids:
                target_ids.append(mid)
    if missing:
        raise RepairError("VALIDATION_ERROR", "Some conflicts are not in this version.", missing)
    if not target_ids:
        raise RepairError("VALIDATION_ERROR", "Select at least one conflict to repair.", {"conflicts": "Choose one or more conflicts."})

    sections = snapshot["sections"]
    teachers = snapshot["teachers"]
    rooms = snapshot["rooms"]
    work: list[dict] = [dict(m, slot_ids=list(m.get("slot_ids") or [m["slot_id"]])) for m in meetings]
    loads = _loads(work, snapshot)

    def load_fits(teacher_id: str, extra: int, replace_hours: int = 0) -> bool:
        teacher = teachers.get(teacher_id) or {}
        limit = int(teacher.get("weekly_limit_hours", 0)) + int(teacher.get("extra_hours", 0))
        duties = int(teacher.get("other_duties_hours", 0))
        if limit <= 0:
            return True
        return loads[teacher_id] - replace_hours + extra + duties <= limit

    def qualified_candidates(course_id: str, section_id: str, exclude: set[str]) -> list[dict]:
        out = []
        for tid, t in teachers.items():
            if tid in exclude:
                continue
            if not t.get("is_active", True):
                continue
            if "qualified_course_ids" in t and course_id not in set(t["qualified_course_ids"]):
                continue
            out.append(t)
        return out

    for mid in target_ids:
        idx = next((i for i, m in enumerate(work) if str(m.get("id")) == str(mid)), None)
        if idx is None:
            continue
        meeting = work[idx]
        if meeting.get("locked"):
            sec_lock = section_label(snapshot, meeting["section_id"])
            raise RepairError(
                "NOT_SOLVABLE",
                f"{sec_lock} {meeting.get('group_label') or 'whole section'} is locked. Unlock it before a repair.",
                {f"meeting.{mid}": "Locked meeting."},
            )
        codes = codes_by_meeting[mid]
        sec_name = str(sections[meeting["section_id"]]["name"])
        duration = int(meeting.get("duration_hours", 1))
        students = int(meeting.get("students", 0))
        whole_section = meeting.get("group_label") in (None, "", sec_name)

        if "ROOM_CAPACITY" in codes and allow_split and whole_section and students > 1:
            work.pop(idx)
            loads[meeting["teacher_id"]] -= duration
            size_a = math.ceil(students / 2)
            size_b = students - size_a
            groups = [(f"{sec_name}1", size_a), (f"{sec_name}2", size_b)]
            orig_teacher = meeting["teacher_id"]
            used_teachers: set[str] = set()
            created: list[dict] = []
            for position, (label, size) in enumerate(groups):
                if position == 0 and load_fits(orig_teacher, duration):
                    teacher_id = orig_teacher
                else:
                    pool = [
                        t for t in qualified_candidates(meeting["course_id"], meeting["section_id"], used_teachers)
                        if t["id"] != orig_teacher or position > 0
                    ]
                    pool = [t for t in pool if load_fits(t["id"], duration)]
                    if not pool:
                        raise RepairError(
                            "NOT_SOLVABLE",
                            f"No qualified teacher has free hours for group {label}.",
                            {f"teacher.{label}": "Add a qualified teacher or approve extra hours."},
                        )
                    pool.sort(
                        key=lambda t: (
                            -(int(t.get("weekly_limit_hours", 0)) + int(t.get("extra_hours", 0))
                              - loads[t["id"]] - int(t.get("other_duties_hours", 0))),
                            str(t.get("name", "")).lower(),
                        )
                    )
                    teacher_id = pool[0]["id"]
                used_teachers.add(teacher_id)
                candidate = {
                    "id": f"new:{meeting['section_id']}:{meeting['course_id']}:{label}:{meeting.get('kind', 'theory')}",
                    "key": None,
                    "section_id": meeting["section_id"],
                    "course_id": meeting["course_id"],
                    "teacher_id": teacher_id,
                    "room_id": meeting["room_id"],
                    "slot_id": meeting["slot_id"],
                    "slot_ids": list(meeting["slot_ids"]),
                    "kind": meeting.get("kind", "theory"),
                    "room_kind": meeting.get("room_kind", "classroom"),
                    "duration_hours": duration,
                    "group_label": label,
                    "students": size,
                    "locked": False,
                }
                keep_room = rooms.get(meeting["room_id"]) or {}
                keep_ok = (
                    position == 0
                    and teacher_id == orig_teacher
                    and room_fits_kind(candidate["room_kind"], keep_room.get("kind", ""))
                    and int(keep_room.get("capacity", 0)) >= size
                )
                if keep_ok and not _clashes(work + created, candidate, meeting["room_id"], meeting["slot_ids"]):
                    pass  # keep the original slot and room
                else:
                    cell = _find_cell(work + created, candidate, snapshot)
                    if cell is None:
                        raise RepairError(
                            "NOT_SOLVABLE",
                            f"No free slot for {section_label(snapshot, meeting['section_id'])} {label} ({duration} h).",
                            {f"slot.{label}": "Free a teacher or a room in another slot."},
                        )
                    candidate["room_id"], candidate["slot_ids"] = cell
                    candidate["slot_id"] = cell[1][0]
                loads[teacher_id] += duration
                created.append(candidate)
            work.extend(created)
            continue

        if "ROOM_CAPACITY" in codes and not allow_split and whole_section:
            raise RepairError(
                "NOT_SOLVABLE",
                room_size_error(snapshot, meeting["section_id"], students, meeting.get("room_kind", "classroom")),
                {"conflicts": "Allow the split group proposal or add a larger room."},
            )

        # Other conflicts: move the meeting to a valid cell.
        others = [m for m in work if m is not meeting]
        cell = _find_cell(others, meeting, snapshot)
        if cell is None:
            raise RepairError(
                "NOT_SOLVABLE",
                f"No free slot for {section_label(snapshot, meeting['section_id'])} ({duration} h).",
                {"conflicts": "Free a teacher, a room or a section in another slot."},
            )
        meeting["room_id"], meeting["slot_ids"] = cell
        meeting["slot_id"] = cell[1][0]

    new_conflicts = check_hard_rules(work, snapshot)

    def fingerprint(m: dict) -> tuple:
        return (
            str(m["section_id"]),
            str(m["course_id"]),
            group_key(m),
            m.get("kind", "theory"),
            int(m.get("duration_hours", 1)),
            tuple(sorted(str(s) for s in (m.get("slot_ids") or [m["slot_id"]]))),
            str(m["room_id"]),
            str(m["teacher_id"]),
            int(m.get("students", 0)),
        )

    old_prints = {fingerprint(m) for m in meetings}
    changed = [m for m in work if fingerprint(m) not in old_prints]
    if max_changes is not None and len(changed) > max_changes:
        raise RepairError(
            "NOT_SOLVABLE",
            f"The repair changes {len(changed)} meetings. The limit is {max_changes}.",
            {"max_changes": f"{len(changed)} meetings would change."},
        )

    loads = _loads(work, snapshot)
    changes: list[dict] = []
    for m in changed:
        teacher = teachers.get(m["teacher_id"]) or {}
        room = rooms.get(m["room_id"]) or {}
        changes.append(
            {
                "meeting_id": m.get("id"),
                "section_id": str(m["section_id"]),
                "section": sections[m["section_id"]]["name"],
                "group": m.get("group_label") or "Whole section",
                "students": int(m.get("students", 0)),
                "slot": slot_label(snapshot, m["slot_ids"][0]),
                "slot_ids": list(m["slot_ids"]),
                "room": room.get("name") or room.get("code"),
                "room_id": str(m["room_id"]),
                "teacher": teacher.get("name"),
                "teacher_id": str(m["teacher_id"]),
                "load_after": int(loads[m["teacher_id"]]),
            }
        )
    return {
        "ok": True,
        "meetings": work,
        "conflicts": new_conflicts,
        "hard_conflicts": len(new_conflicts),
        "changed_meetings": len(changed),
        "changes": changes,
    }


class RepairError(Exception):
    def __init__(self, code: str, message: str, fields: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields or {}
