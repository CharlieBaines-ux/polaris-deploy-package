from datetime import date
from decimal import Decimal

import pytest

from app.models import Employee, EmployeeCapacity
from app.services.effective_dating_service import EffectiveDatingError, add_version, get_as_at, history


@pytest.fixture
def emp(db):
    e = Employee(employee_id="T1")
    db.add(e)
    db.flush()
    add_version(db, EmployeeCapacity, "employee_pk", e.id, {"fte": Decimal("1.0")}, date(2024, 1, 1))
    return e


def test_new_version_closes_previous_with_exclusive_end(db, emp):
    add_version(db, EmployeeCapacity, "employee_pk", emp.id, {"fte": Decimal("0.5")}, date(2024, 6, 1))
    rows = history(db, EmployeeCapacity, "employee_pk", emp.id)
    assert rows[0].effective_to == date(2024, 6, 1)
    assert rows[1].effective_to is None


def test_as_at_returns_version_in_force(db, emp):
    add_version(db, EmployeeCapacity, "employee_pk", emp.id, {"fte": Decimal("0.5")}, date(2024, 6, 1))
    f = lambda d: get_as_at(db, EmployeeCapacity, "employee_pk", emp.id, d).fte  # noqa: E731
    assert f(date(2024, 5, 31)) == Decimal("1.0")
    assert f(date(2024, 6, 1)) == Decimal("0.5")  # boundary belongs to the new version


def test_as_at_before_first_version_is_none(db, emp):
    assert get_as_at(db, EmployeeCapacity, "employee_pk", emp.id, date(2023, 12, 31)) is None


@pytest.mark.parametrize("bad", [date(2024, 1, 1), date(2023, 1, 1)])
def test_rejects_backdated_or_same_day_version(db, emp, bad):
    with pytest.raises(EffectiveDatingError):
        add_version(db, EmployeeCapacity, "employee_pk", emp.id, {"fte": Decimal("0.5")}, bad)
