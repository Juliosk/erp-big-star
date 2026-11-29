"""Exact bounded values; monetary policy never inherits the ambient Decimal context."""

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Context, Decimal, localcontext
from uuid import UUID

from erp.modules.payroll.domain.errors import PayrollError

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def calculation_context() -> Context:
    return Context(prec=40, rounding=ROUND_HALF_UP)


def amount(value: Decimal) -> Decimal:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or value < 0
        or value > Decimal("1000000000000")
    ):
        raise PayrollError("A finite, nonnegative bounded Decimal is required.")
    with localcontext(calculation_context()):
        canonical = value.quantize(CENT)
    if canonical != value:
        raise PayrollError("Monetary inputs require exact cents.")
    return canonical


def rounded(value: Decimal) -> Decimal:
    with localcontext(calculation_context()):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)


def truncated(value: Decimal) -> Decimal:
    with localcontext(calculation_context()):
        return value.quantize(CENT, rounding=ROUND_DOWN)


def decimal_range(value: Decimal, *, minimum: str = "0", maximum: str = "1000000") -> None:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or not Decimal(minimum) <= value <= Decimal(maximum)
    ):
        raise PayrollError("Decimal quantity or rate is out of range.")


def integer(value: int, *, minimum: int = 0, maximum: int = 2_147_483_647) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise PayrollError("Integer quantity is out of range.")


def identity(value: UUID) -> None:
    if not isinstance(value, UUID) or value.int == 0:
        raise PayrollError("A nonzero UUID is required.")


def reference(value: str) -> None:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > 250
        or not value.isprintable()
    ):
        raise PayrollError("A canonical, printable reference is required.")


def period(value: date) -> None:
    if type(value) is not date or value.day != 1:
        raise PayrollError("Competence must be the first day of its month.")


__all__ = [
    "CENT",
    "ZERO",
    "amount",
    "calculation_context",
    "decimal_range",
    "identity",
    "integer",
    "period",
    "reference",
    "rounded",
    "truncated",
]
