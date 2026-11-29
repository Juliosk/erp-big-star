"""Strong ETags and exact-decimal HTTP inputs, independent of infrastructure."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from erp.modules.payroll.api.boundary import require_version
from erp.modules.payroll.api.schemas import EnrollmentInput
from erp.platform.errors import ApplicationError


@pytest.mark.parametrize(
    "header", [None, "1", 'W/"1"', '"01"', '"-1"', "*", '"1","2"', '"2147483648"']
)
def test_invalid_or_missing_etags_never_become_a_write_version(header: str | None) -> None:
    with pytest.raises(ApplicationError):
        require_version(header)


@pytest.mark.parametrize("version", [0, 1, 2147483647])
def test_strong_etags_are_exact(version: int) -> None:
    assert require_version(f'"{version}"') == version


def test_floating_money_is_rejected_before_domain_conversion() -> None:
    with pytest.raises(ValidationError):
        EnrollmentInput.model_validate(
            {
                "employee_id": str(uuid4()),
                "salary": 0.1,
                "monthly_hours": "220",
                "dependants": 0,
                "apprentice": False,
                "cpf": "52998224725",
                "partner_id": str(uuid4()),
                "account_id": str(uuid4()),
                "policy": {"reference": "ACT/2026"},
            }
        )
