"""Exact scalar boundaries shared by compatibility adapters; never guess timezones."""

from datetime import UTC, date, datetime
from decimal import Context, Decimal, DecimalException, localcontext
from zoneinfo import ZoneInfo


class DatabaseValueError(ValueError):
    """A provider returned data that cannot be normalized without loss."""


def exact_decimal(value: object, *, precision: int = 18, scale: int = 2) -> Decimal:
    if (
        type(precision) is not int
        or type(scale) is not int
        or not 1 <= precision <= 38
        or not 0 <= scale <= precision
    ):
        raise DatabaseValueError("Invalid exact numeric definition.")
    if not isinstance(value, Decimal | int | str) or isinstance(value, bool):
        raise DatabaseValueError(
            "Decimal, integer or decimal text required; floating-point is forbidden."
        )
    try:
        with localcontext(Context(prec=max(precision + 2, 40))):
            number = Decimal(value)
            if not number.is_finite() or abs(number) >= Decimal(10) ** (precision - scale):
                raise DatabaseValueError("Numeric value exceeds the declared precision.")
            normalized = number.quantize(Decimal(1).scaleb(-scale))
            if normalized != number:
                raise DatabaseValueError("Numeric normalization would round significant decimals.")
            return normalized
    except DecimalException:
        raise DatabaseValueError("Invalid exact numeric value.") from None


def utc_datetime(value: object, *, source_timezone: ZoneInfo | None = None) -> datetime:
    if not isinstance(value, datetime):
        raise DatabaseValueError("A typed timestamp is required.")
    if value.tzinfo is None or value.utcoffset() is None:
        if not isinstance(source_timezone, ZoneInfo):
            raise DatabaseValueError(
                "A legacy naive timestamp requires an explicit source timezone."
            )
        earlier = value.replace(tzinfo=source_timezone, fold=0)
        later = value.replace(tzinfo=source_timezone, fold=1)
        if (
            earlier.utcoffset() != later.utcoffset()
            or earlier.astimezone(UTC).astimezone(source_timezone).replace(tzinfo=None) != value
        ):
            raise DatabaseValueError("Ambiguous or nonexistent legacy local timestamp.")
        value = earlier
    return value.astimezone(UTC)


def calendar_date(value: object) -> date:
    if type(value) is not date:
        raise DatabaseValueError("A calendar date cannot be inferred from a timestamp or text.")
    return value


__all__ = ["DatabaseValueError", "calendar_date", "exact_decimal", "utc_datetime"]
