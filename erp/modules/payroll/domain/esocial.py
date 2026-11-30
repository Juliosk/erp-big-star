"""Immutable eSocial evidence and exact, side-effect-free payroll reconciliation."""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Context, Decimal, localcontext
from enum import StrEnum
from uuid import UUID

from erp.modules.payroll.domain.errors import PayrollError, PayrollScopeError


class EsocialError(PayrollError):
    code = "ESOCIAL_INVALID_RETURN"


class EventType(StrEnum):
    INSS = "S-5001"
    IRRF = "S-5002"
    FGTS = "S-5003"
    COMPANY_INSS = "S-5011"
    COMPANY_FGTS = "S-5013"


class CheckStatus(StrEnum):
    MATCHED = "MATCHED"
    VALUE_MISMATCH = "VALUE_MISMATCH"
    MISSING_RETURN = "MISSING_RETURN"
    MISSING_PAYROLL = "MISSING_PAYROLL"
    AMBIGUOUS = "AMBIGUOUS"
    NOT_COMPARABLE = "NOT_COMPARABLE"


FIELDS = {
    EventType.INSS: ("INSS_BASE", "INSS_DUE", "INSS_WITHHELD", "INSS_RUBRIC"),
    EventType.IRRF: ("IRRF_WAGES", "IRRF_INSS", "IRRF"),
    EventType.FGTS: ("FGTS_BASE", "FGTS"),
    EventType.COMPANY_INSS: ("INSS_DUE", "INSS_WITHHELD"),
    EventType.COMPANY_FGTS: ("FGTS_BASE", "FGTS"),
}


def assessment(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(
        r"[12][0-9]{3}(?:-(?:0[1-9]|1[0-2]))?", value
    ):
        raise EsocialError("An explicit monthly or annual assessment period is required.")


def exact(value: Decimal) -> None:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
        or value > Decimal("99999999999999.99")
        or int(value.as_tuple().exponent) < -2
    ):
        raise EsocialError("Nonnegative, exact cent amounts are required.")


@dataclass(frozen=True, slots=True)
class ReturnMetric:
    name: str
    value: Decimal = field(repr=False)
    reference_period: str
    payment_date: date | None = None

    def __post_init__(self) -> None:
        if self.name not in {item for names in FIELDS.values() for item in names}:
            raise EsocialError("Unknown reconciliation metric.")
        assessment(self.reference_period)
        exact(self.value)
        if self.payment_date is not None and type(self.payment_date) is not date:
            raise EsocialError("Typed payment date required.")


@dataclass(frozen=True, slots=True)
class Totalizer:
    event_id: str
    event_type: EventType
    period: str
    employer_kind: str
    employer_registration: str = field(repr=False)
    receipt: str
    cpf: str | None = field(repr=False)
    metrics: tuple[ReturnMetric, ...] = field(repr=False)
    gaps: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        assessment(self.period)
        if (
            not isinstance(self.event_type, EventType)
            or not re.fullmatch(r"ID[A-Za-z0-9]{1,98}", self.event_id)
            or not re.fullmatch(r"[A-Za-z0-9.-]{1,100}", self.receipt)
        ):
            raise EsocialError("Event identity and source receipt are required.")
        if self.employer_kind not in {"1", "2"} or not re.fullmatch(
            r"(?:[A-Z0-9]{8}|[0-9]{11}|[A-Z0-9]{14})", self.employer_registration
        ):
            raise EsocialError("Invalid employer identification.")
        worker = self.event_type in {EventType.INSS, EventType.IRRF, EventType.FGTS}
        if worker != (self.cpf is not None) or (
            self.cpf is not None and not re.fullmatch(r"[0-9]{11}", self.cpf)
        ):
            raise EsocialError("Worker and employer totalizers have different scopes.")
        if not isinstance(self.metrics, tuple) or any(
            not isinstance(m, ReturnMetric) or m.name not in FIELDS[self.event_type]
            for m in self.metrics
        ):
            raise EsocialError("Immutable typed event metrics required.")
        if not isinstance(self.gaps, tuple) or any(
            not re.fullmatch(r"[A-Z0-9_:.\-/]{1,120}", g) for g in self.gaps
        ):
            raise EsocialError("Invalid evidence gaps.")


@dataclass(frozen=True, slots=True)
class PayrollEvidence:
    company_id: UUID
    employee_id: UUID
    stub_id: UUID
    batch_id: UUID
    cpf: str = field(repr=False)
    competence: date
    payment_date: date
    fingerprint: str
    values: tuple[tuple[str, Decimal], ...] = field(repr=False)

    def __post_init__(self) -> None:
        if any(
            not isinstance(i, UUID) or not i.int
            for i in (self.company_id, self.employee_id, self.stub_id, self.batch_id)
        ) or not re.fullmatch(r"[0-9]{11}", self.cpf):
            raise EsocialError("Frozen payroll identity required.")
        if (
            type(self.competence) is not date
            or self.competence.day != 1
            or type(self.payment_date) is not date
            or self.payment_date < self.competence
            or not re.fullmatch(r"[a-f0-9]{64}", self.fingerprint)
        ):
            raise EsocialError("Frozen payroll period and fingerprint required.")
        if (
            not isinstance(self.values, tuple)
            or len(dict(self.values)) != len(self.values)
            or set(dict(self.values)) != {n for names in FIELDS.values() for n in names}
        ):
            raise EsocialError("Complete immutable payroll metrics required.")
        for _, value in self.values:
            exact(value)


@dataclass(frozen=True, slots=True)
class Comparison:
    event_type: EventType
    employee_ids: tuple[UUID, ...]
    cpf_masked: str | None
    metric: str
    expected: Decimal | None = field(repr=False)
    actual: Decimal | None = field(repr=False)
    delta: Decimal | None = field(repr=False)
    status: CheckStatus
    event_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Reconciliation:
    checks: tuple[Comparison, ...]
    gaps: tuple[str, ...]

    @property
    def status(self) -> str:
        if any(
            c.status
            in {
                CheckStatus.VALUE_MISMATCH,
                CheckStatus.MISSING_RETURN,
                CheckStatus.MISSING_PAYROLL,
                CheckStatus.AMBIGUOUS,
            }
            for c in self.checks
        ):
            return "DISCREPANCY_DETECTED"
        return (
            "INCOMPLETE"
            if self.gaps or any(c.status is CheckStatus.NOT_COMPARABLE for c in self.checks)
            else "MATCHED"
        )


class EsocialReconciliationEngine:
    def reconcile(
        self,
        company_id: UUID,
        competence: date,
        payroll: tuple[PayrollEvidence, ...],
        returns: tuple[Totalizer, ...],
        *,
        tolerance: Decimal = Decimal("0.00"),
    ) -> Reconciliation:
        if (
            not isinstance(company_id, UUID)
            or not company_id.int
            or type(competence) is not date
            or competence.day != 1
        ):
            raise EsocialError("Typed reconciliation scope required.")
        exact(tolerance)
        if (
            tolerance > Decimal("0.01")
            or not isinstance(payroll, tuple)
            or not isinstance(returns, tuple)
        ):
            raise EsocialError("Unsupported reconciliation policy.")
        if any(p.company_id != company_id or p.competence != competence for p in payroll):
            raise PayrollScopeError("Payroll evidence is outside this reconciliation.")
        if len({p.stub_id for p in payroll}) != len(payroll) or len(
            {r.event_id for r in returns}
        ) != len(returns):
            raise EsocialError("Duplicate comparison evidence.")
        period = competence.strftime("%Y-%m")
        gaps = {g for r in returns for g in r.gaps}
        gaps.add("RUBRIC_DETAIL_REQUIRES_SOURCE_S1200_S1210")
        if not payroll:
            gaps.add("NO_CLOSED_PAYROLL_EVIDENCE")
        for r in returns:
            if len(r.period) == 4:
                gaps.add("ANNUAL_RETURN_OUTSIDE_MONTHLY_PAYROLL")
        checks = []
        with localcontext(Context(prec=38)):
            for event_type, names in FIELDS.items():
                workers = event_type in {EventType.INSS, EventType.IRRF, EventType.FGTS}
                cpfs = (
                    sorted(
                        {p.cpf for p in payroll}
                        | {
                            r.cpf
                            for r in returns
                            if r.event_type is event_type and r.cpf is not None
                        }
                    )
                    if workers
                    else [None]
                )
                for cpf in cpfs:
                    expected_items = tuple(p for p in payroll if not workers or p.cpf == cpf)
                    selected = tuple(
                        r
                        for r in returns
                        if r.event_type is event_type
                        and r.cpf == cpf
                        and (
                            r.period == period
                            or (
                                event_type is EventType.IRRF
                                and any(m.reference_period == period for m in r.metrics)
                            )
                        )
                    )
                    # A source-return identity is not a revision cursor. Do not choose a latest file implicitly.
                    ambiguous = len(selected) > 1
                    for name in names:
                        metrics = tuple(
                            m
                            for r in selected
                            for m in r.metrics
                            if m.name == name and m.reference_period == period
                        )
                        comparable = tuple(
                            p
                            for p in expected_items
                            if event_type is not EventType.IRRF
                            or any(
                                m.payment_date == p.payment_date
                                and r.period == p.payment_date.strftime("%Y-%m")
                                for r in selected
                                for m in r.metrics
                                if m.name == name and m.reference_period == period
                            )
                        )
                        expected = (
                            sum((dict(p.values)[name] for p in expected_items), Decimal("0.00"))
                            if expected_items
                            else None
                        )
                        actual = (
                            sum((m.value for m in metrics), Decimal("0.00")) if metrics else None
                        )
                        delta = None if expected is None or actual is None else actual - expected
                        if ambiguous:
                            status = CheckStatus.AMBIGUOUS
                        elif not expected_items:
                            status = CheckStatus.MISSING_PAYROLL
                        elif not selected:
                            status = CheckStatus.MISSING_RETURN
                        elif not metrics or len(comparable) != len(expected_items):
                            status = CheckStatus.NOT_COMPARABLE
                        elif abs(delta or Decimal(0)) > tolerance:
                            status = CheckStatus.VALUE_MISMATCH
                        else:
                            status = CheckStatus.MATCHED
                        checks.append(
                            Comparison(
                                event_type,
                                tuple(p.employee_id for p in expected_items),
                                None if cpf is None else "***" + cpf[-2:],
                                name,
                                expected,
                                actual,
                                delta,
                                status,
                                tuple(r.event_id for r in selected),
                            )
                        )
        return Reconciliation(tuple(checks), tuple(sorted(gaps)))
