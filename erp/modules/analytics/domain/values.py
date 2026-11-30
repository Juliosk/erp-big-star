"""Shared analytical identity, exact arithmetic and immutable temporal scope."""

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Context, Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ARITHMETIC = Context(prec=50, rounding=ROUND_HALF_UP)
ZERO = Decimal("0")


class AnalyticsError(ValueError):
    code = "ANALYTICS_INVALID_INPUT"


class AnalyticsScopeError(AnalyticsError):
    code = "ANALYTICS_SCOPE_CONFLICT"


class AnalyticsCurrencyError(AnalyticsError):
    code = "ANALYTICS_CURRENCY_CONFLICT"


class DuplicateFactError(AnalyticsError):
    code = "ANALYTICS_DUPLICATE_FACT"


def identity(value: UUID) -> None:
    if not isinstance(value, UUID) or not value.int:
        raise AnalyticsError("A nonzero analytical identity is required.")


def day(value: date) -> None:
    if type(value) is not date:
        raise AnalyticsError("An explicit business date is required.")


def instant(value: datetime) -> datetime:
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise AnalyticsError("An aware evidence cutoff is required.")
    return value.astimezone(UTC)


def exact(value: Decimal, *, scale: int = 4, nonnegative: bool = False) -> None:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value.copy_abs() > Decimal("999999999999999.999999")
        or int(value.as_tuple().exponent) < -scale
        or (nonnegative and value < 0)
    ):
        raise AnalyticsError(
            "Exact finite Decimal input within the declared precision is required."
        )


class Source(StrEnum):
    FISCAL = "fiscal"
    ORDERS = "orders"
    PRODUCTION = "production"
    FINANCE = "finance"
    PAYROLL = "payroll"
    HR = "hr"


@dataclass(frozen=True, slots=True)
class Period:
    start: date
    end: date

    def __post_init__(self) -> None:
        day(self.start)
        day(self.end)
        if self.end < self.start:
            raise AnalyticsError("Period boundaries are reversed.")

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def calendar_months(self) -> int | None:
        if (
            self.start.day != 1
            or self.end.day != calendar.monthrange(self.end.year, self.end.month)[1]
        ):
            return None
        return (self.end.year - self.start.year) * 12 + self.end.month - self.start.month + 1

    def contains(self, value: date) -> bool:
        day(value)
        return self.start <= value <= self.end


@dataclass(frozen=True, slots=True)
class AnalyticsScope:
    company_id: UUID
    period: Period
    as_of: datetime
    currency: str = "BRL"
    timezone: str = "America/Sao_Paulo"

    def __post_init__(self) -> None:
        identity(self.company_id)
        if not isinstance(self.period, Period):
            raise AnalyticsError("A typed analytical period is required.")
        object.__setattr__(self, "as_of", instant(self.as_of))
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise AnalyticsCurrencyError(
                "One explicit alpha-3 currency is required; no implicit FX."
            )
        try:
            ZoneInfo(self.timezone)
        except TypeError, ValueError, ZoneInfoNotFoundError:
            raise AnalyticsError("An explicit company IANA timezone is required.") from None
        if self.period.end > self.as_of_on:
            raise AnalyticsError("Observed KPIs cannot include a future business period.")

    @property
    def as_of_on(self) -> date:
        return self.as_of.astimezone(ZoneInfo(self.timezone)).date()


@dataclass(frozen=True, slots=True)
class FactKey:
    company_id: UUID
    source: Source
    id: UUID
    on: date
    observed_at: datetime
    currency: str = "BRL"

    def __post_init__(self) -> None:
        identity(self.company_id)
        identity(self.id)
        day(self.on)
        if not isinstance(self.source, Source):
            raise AnalyticsError("A canonical source owner is required.")
        object.__setattr__(self, "observed_at", instant(self.observed_at))
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise AnalyticsCurrencyError("Fact currency must be explicit.")


def owned(key: FactKey, source: Source) -> None:
    if not isinstance(key, FactKey) or key.source is not source:
        raise AnalyticsError("Fact identity does not match its authoritative owner.")


class AnalyticFact(Protocol):
    @property
    def key(self) -> FactKey: ...


@dataclass(frozen=True, slots=True, repr=False)
class FactSet[T: AnalyticFact]:
    """Curated facts, one version per source identity; completeness is never inferred."""

    facts: tuple[T, ...]
    complete: bool

    def __post_init__(self) -> None:
        if (
            not isinstance(self.facts, tuple)
            or len(self.facts) > 100000
            or type(self.complete) is not bool
            or any(not isinstance(getattr(f, "key", None), FactKey) for f in self.facts)
        ):
            raise AnalyticsError(
                "Bounded immutable typed facts and explicit completeness are required."
            )
        if len({(f.key.source, f.key.id) for f in self.facts}) != len(self.facts):
            raise DuplicateFactError("Curate one version per source identity before calculation.")

    def select(
        self, scope: AnalyticsScope, expected: type[T], *, position: bool = False
    ) -> tuple[T, ...]:
        if not isinstance(scope, AnalyticsScope) or any(
            not isinstance(f, expected) for f in self.facts
        ):
            raise AnalyticsError("Typed scope and homogeneous analytical facts are required.")
        for fact in self.facts:
            if fact.key.company_id != scope.company_id:
                raise AnalyticsScopeError(
                    "Fact belongs to another company, including outside-period facts."
                )
            if fact.key.currency != scope.currency:
                raise AnalyticsCurrencyError(
                    "Mixed analytical currencies require an explicit FX contract."
                )
            if position and (fact.key.on != scope.period.end or fact.key.observed_at > scope.as_of):
                raise AnalyticsError(
                    "Stock positions must be curated at the exact business cutoff date."
                )
        return tuple(
            f
            for f in self.facts
            if f.key.observed_at <= scope.as_of and (position or scope.period.contains(f.key.on))
        )
