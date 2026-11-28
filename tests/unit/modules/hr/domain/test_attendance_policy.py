"""Explicit agreements, compensation deadlines and night decisions."""

from dataclasses import replace
from datetime import date, time
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from erp.modules.hr.domain.attendance_policy import (
    AttendancePolicy,
    TimeBankAgreement,
    TimeBankKind,
)
from erp.modules.hr.domain.time_attendance import NightExtensionPolicy

AGREEMENT = TimeBankAgreement(
    "CCT-2026", TimeBankKind.COLLECTIVE, date(2026, 1, 1), date(2026, 12, 31), 12
)


def test_deadlines_use_calendar_months_and_keep_the_agreement_reference() -> None:
    assert AGREEMENT.expiry(date(2026, 2, 28)) == date(2027, 2, 28)
    individual = replace(AGREEMENT, kind=TimeBankKind.INDIVIDUAL_WRITTEN, compensation_months=6)
    assert individual.expiry(date(2026, 8, 31)) == date(2027, 2, 28)
    same_month = replace(AGREEMENT, kind=TimeBankKind.SAME_MONTH, compensation_months=0)
    assert same_month.expiry(date(2026, 2, 1)) == date(2026, 2, 28)
    with pytest.raises(ValueError, match="cover"):
        AGREEMENT.expiry(date(2027, 1, 1))


@pytest.mark.parametrize(
    "change",
    [
        {"reference": ""},
        {"valid_until": date(2025, 1, 1)},
        {"kind": "UNKNOWN"},
        {"compensation_months": True},
        {"compensation_months": 13},
        {"compensation_months": -1},
        {"compensation_months": 0},
        {"kind": TimeBankKind.INDIVIDUAL_WRITTEN, "compensation_months": 7},
    ],
)
def test_invalid_agreements_are_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"agreement|Compensation|horizon"):
        replace(AGREEMENT, **change)


def test_attendance_policy_requires_an_auditable_night_decision() -> None:
    policy = AttendancePolicy("URBAN-1", ZoneInfo("America/Sao_Paulo"))
    assert policy.night_extension is NightExtensionPolicy.REVIEW
    with pytest.raises(ValueError, match="justification"):
        replace(policy, night_extension=NightExtensionPolicy.APPLY)
    applied = replace(
        policy,
        night_extension=NightExtensionPolicy.APPLY,
        night_justification="Validated urban shift policy",
    )
    assert applied.night_justification
    with pytest.raises(ValueError, match="versioned"):
        replace(policy, reference="")
    with pytest.raises(ValueError, match="whole minute"):
        replace(policy, day_boundary=time(12, 0, 1))
    with pytest.raises(ValueError, match="decision"):
        replace(policy, night_extension="unknown")  # type: ignore[arg-type]
