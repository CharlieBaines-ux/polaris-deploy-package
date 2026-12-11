"""Apply organisation design changes to an in-memory snapshot. Each function returns a new snapshot; the input and
the live records are left alone. A change that does not fit the structure raises ``ChangeError`` (never guessed)."""
from dataclasses import replace
from typing import Any

from app.services.org_design_service import (
    CHILD_LEVEL, PARENT_LEVEL, Snapshot, Unit, departments_under,
)


class ChangeError(ValueError):
    pass


def _label(level: str) -> str:
    return level.replace("_", " ")


def _unit(snap: Snapshot, level: str, code: str) -> Unit:
    unit = snap.units.get((level, code))
    if unit is None:
        raise ChangeError(f"Unknown {_label(level)}: {code}")
    return unit


def _with_units(snap: Snapshot, changed: dict, removed: tuple = ()) -> Snapshot:
    units = {k: v for k, v in snap.units.items() if k not in removed}
    units.update(changed)
    return snap.with_(units=units)


def add_unit(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    level, code = p["level"], p["code"]
    if (level, code) in snap.units:
        raise ChangeError(f"The {_label(level)} {code} already exists")
    parent = p.get("parent_code")
    if level == "business_unit":
        if parent:
            raise ChangeError("A business unit sits directly under the group and takes no parent")
    else:
        if not parent:
            raise ChangeError(f"A new {_label(level)} needs a parent {_label(PARENT_LEVEL[level])}")
        _unit(snap, PARENT_LEVEL[level], parent)
    return _with_units(snap, {(level, code): Unit(level, code, p["name"], parent or None)})


def rename_unit(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    unit = _unit(snap, p["level"], p["code"])
    return _with_units(snap, {(unit.level, unit.code): replace(unit, name=p["name"])})


def move_unit(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    level = p["level"]
    if level not in PARENT_LEVEL:
        raise ChangeError("A business unit has no parent level to move to; only divisions and departments move")
    unit = _unit(snap, level, p["code"])
    _unit(snap, PARENT_LEVEL[level], p["parent_code"])
    if unit.parent_code == p["parent_code"]:
        raise ChangeError(f"The {_label(level)} {unit.code} is already under {p['parent_code']}")
    return _with_units(snap, {(level, unit.code): replace(unit, parent_code=p["parent_code"])})


def merge_unit(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    level, code, into = p["level"], p["code"], p["into_code"]
    if code == into:
        raise ChangeError(f"The {_label(level)} {code} cannot be merged into itself")
    _unit(snap, level, code)
    _unit(snap, level, into)
    if level == "department":
        return snap.with_(
            units={k: v for k, v in snap.units.items() if k != (level, code)},
            people=tuple(replace(x, department=into) if x.department == code else x for x in snap.people),
            seats=None if snap.seats is None else tuple(
                replace(s, department=into) if s.department == code else s for s in snap.seats),
            openings=None if snap.openings is None else tuple(
                replace(o, department=into) if o.department == code else o for o in snap.openings))
    child = CHILD_LEVEL[level]
    moved = {k: replace(u, parent_code=into) for k, u in snap.units.items() if u.level == child and u.parent_code == code}
    return _with_units(snap, moved, removed=((level, code),))


def remove_unit(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    level, code = p["level"], p["code"]
    _unit(snap, level, code)
    child = CHILD_LEVEL.get(level)
    busy = child is not None and any(u.level == child and u.parent_code == code for u in snap.units.values())
    if level == "department":
        busy = (any(x.department == code for x in snap.people)
                or any(s.department == code for s in snap.seats or ())
                or any(o.department == code for o in snap.openings or ()))
    if busy:
        raise ChangeError(f"The {_label(level)} {code} is not empty: move or merge what is in it first")
    return _with_units(snap, {}, removed=((level, code),))


def move_positions(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    dept = p["department_code"]
    _unit(snap, "department", dept)
    if snap.seats is None:
        raise ChangeError("Positions are not visible to you, so they cannot be moved")
    ids = set(p["position_ids"])
    unknown = sorted(ids - {s.position_id for s in snap.seats})
    if unknown:
        raise ChangeError(f"Unknown position: {', '.join(unknown[:10])} (only approved positions can be moved)")
    return snap.with_(
        seats=tuple(replace(s, department=dept) if s.position_id in ids else s for s in snap.seats),
        openings=None if snap.openings is None else tuple(
            replace(o, department=dept) if o.position_id in ids else o for o in snap.openings),
        # a person moves with their seat; someone split across seats moves only when all of them move
        people=tuple(replace(x, department=dept) if x.position_ids and set(x.position_ids) <= ids else x
                     for x in snap.people))


def set_owner(snap: Snapshot, p: dict[str, Any]) -> Snapshot:
    level, code = p["level"], p["code"]
    _unit(snap, level, code)
    known = set(snap.titles)
    for key in ("slt_member_id", "exco_id"):
        if p.get(key) and p[key] not in known:
            raise ChangeError(f"Unknown employee: {p[key]}")
    deps = departments_under(snap, level, code)

    def owned(x):
        if x.department not in deps:
            return x
        return replace(x, slt_member_id=p.get("slt_member_id") or x.slt_member_id,
                       exco_id=p.get("exco_id") or x.exco_id)

    return snap.with_(people=tuple(owned(x) for x in snap.people))


APPLY = {"add_unit": add_unit, "rename_unit": rename_unit, "move_unit": move_unit, "merge_unit": merge_unit,
         "remove_unit": remove_unit, "move_positions": move_positions, "set_owner": set_owner}


def apply(snap: Snapshot, change_type: str, params: dict[str, Any]) -> Snapshot:
    return APPLY[change_type](snap, params)


def apply_all(snap: Snapshot, changes: list[tuple[int, str, dict[str, Any]]]) -> tuple[Snapshot, list[dict]]:
    """Apply in sequence. A change that no longer fits today's live structure is skipped and reported."""
    skipped = []
    for seq, change_type, params in changes:
        try:
            snap = apply(snap, change_type, params)
        except ChangeError as exc:
            skipped.append({"seq": seq, "change_type": change_type, "reason": str(exc)})
    return snap, skipped


FIELDS = ("name", "parent_code", "headcount", "fte", "cost", "approved_positions", "approved_fte", "vacant_fte",
          "open_vacancies", "vacancy_fte", "slt_owners", "exco_owners")
FIGURES = FIELDS[2:]


def compare(live_tree: dict[str, Any], proposed_tree: dict[str, Any], flatten) -> dict[str, Any]:
    live = {(n["level"], n["code"]): n for n in flatten(live_tree)}
    prop = {(n["level"], n["code"]): n for n in flatten(proposed_tree)}
    order = {lvl: i for i, lvl in enumerate(("group", "business_unit", "division", "department"))}
    rows = []
    for key in sorted(live.keys() | prop.keys(), key=lambda k: (order[k[0]], k[1])):
        a, b = live.get(key), prop.get(key)
        pick = lambda n: None if n is None else {f: n.get(f) for f in FIELDS}  # noqa: E731
        if a is None:
            status = ["added"]
        elif b is None:
            status = ["removed"]
        else:
            status = [s for s, hit in (("moved", a["parent_code"] != b["parent_code"]),
                                       ("renamed", a["name"] != b["name"]),
                                       ("changed", any(a.get(f) != b.get(f) for f in FIGURES))) if hit]
        rows.append({"level": key[0], "code": key[1], "status": status or ["unchanged"],
                     "live": pick(a), "proposed": pick(b)})
    totals = {"live": pick_totals(live_tree), "proposed": pick_totals(proposed_tree)}
    return {"units": rows, "totals": totals}


def pick_totals(node: dict[str, Any]) -> dict[str, Any]:
    return {f: node.get(f) for f in FIGURES if f not in ("slt_owners", "exco_owners")}
