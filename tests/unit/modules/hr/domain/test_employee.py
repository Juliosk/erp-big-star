"""Employment identity and termination invariants."""

from dataclasses import FrozenInstanceError
from datetime import date
from uuid import uuid4

import pytest

from erp.modules.hr.domain import Employee


def test_employment_normalizes_registration_and_preserves_the_original_on_termination() -> None:
    hired_on = date(2026, 10, 1)
    employee = Employee(uuid4(), uuid4(), uuid4(), " 042 ", " Pessoa Teste ", hired_on)

    assert employee.registration_number == "042"
    assert employee.legal_name == "Pessoa Teste"
    assert employee.legal_name not in repr(employee)
    terminated = employee.terminate(hired_on)
    assert terminated.terminated_on == hired_on
    assert terminated.person_id == employee.person_id
    assert employee.terminated_on is None

    with pytest.raises(FrozenInstanceError):
        employee.__setattr__("legal_name", "Changed")
    with pytest.raises(ValueError, match="already ended"):
        terminated.terminate(date(2026, 10, 31))
    with pytest.raises(ValueError, match="precede admission"):
        employee.terminate(date(2026, 9, 30))


@pytest.mark.parametrize(("registration", "name"), [(" ", "Pessoa Teste"), ("42", " ")])
def test_employment_rejects_blank_identity_fields(registration: str, name: str) -> None:
    with pytest.raises(ValueError, match="required"):
        Employee(uuid4(), uuid4(), uuid4(), registration, name, date(2026, 10, 1))
