"""Vendor diagnostics -> stable infrastructure failures, without SQL/PII in messages."""

import re
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm.exc import StaleDataError


class DatabaseErrorKind(StrEnum):
    UNIQUE = "UNIQUE_CONSTRAINT"
    FOREIGN_KEY = "FOREIGN_KEY_CONSTRAINT"
    CHECK = "CHECK_CONSTRAINT"
    NOT_NULL = "NOT_NULL_CONSTRAINT"
    INTEGRITY = "INTEGRITY_CONSTRAINT"
    VERSION = "VERSION_CONFLICT"
    SERIALIZATION = "SERIALIZATION_CONFLICT"
    DEADLOCK = "DEADLOCK"
    LOCK_TIMEOUT = "LOCK_TIMEOUT"
    UNAVAILABLE = "DATABASE_UNAVAILABLE"
    UNKNOWN = "DATABASE_ERROR"


@dataclass(frozen=True, slots=True)
class DatabaseFailure:
    kind: DatabaseErrorKind
    sqlstate: str | None = None
    retryable: bool = False


class DatabaseOperationError(RuntimeError):
    def __init__(self, failure: DatabaseFailure):
        self.failure = failure
        self.code = failure.kind.value
        self.retryable = failure.retryable
        super().__init__(self.code)


_STATES = {
    "23505": DatabaseErrorKind.UNIQUE,
    "23503": DatabaseErrorKind.FOREIGN_KEY,
    "23514": DatabaseErrorKind.CHECK,
    "23502": DatabaseErrorKind.NOT_NULL,
    "40001": DatabaseErrorKind.SERIALIZATION,
    "40P01": DatabaseErrorKind.DEADLOCK,
    "55P03": DatabaseErrorKind.LOCK_TIMEOUT,
    "23000": DatabaseErrorKind.INTEGRITY,
}
_VENDORS = {
    2601: "23505",
    2627: "23505",
    547: "23000",
    515: "23502",
    1205: "40P01",
    1222: "55P03",
    3960: "40001",
    335544349: "23505",
    335544665: "23505",
    335544466: "23503",
    335544558: "23514",
    335544347: "23502",
    335544336: "40P01",
    335544451: "40001",
    335544345: "55P03",
    335544510: "55P03",
}


def _diagnostics(error: BaseException) -> tuple[str | None, set[int]]:
    original = getattr(error, "orig", error)
    state = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    numbers = set()
    for code in ("gdscode", "gds_codes", "sqlcode", "number"):
        raw = getattr(original, code, ())
        for value in raw if isinstance(raw, tuple | list) else (raw,):
            if type(value) is int:
                numbers.add(value)
    arguments = getattr(original, "args", ())
    for value in arguments:
        if type(value) is int:
            numbers.add(value)
        elif isinstance(value, str):
            if state is None and re.fullmatch(r"[0-9A-Z]{5}", value):
                state = value
            # ODBC reports native numbers parenthesized in a diagnostic string.
            if state in {"23000", "40001", "HY000", "HYT00", "HYT01"}:
                # A value embedded in the message is not a native error number.
                numbers.update(
                    int(n)
                    for n in re.findall(
                        r"\((-?[0-9]{3,9})\)(?=\s*(?:\([A-Za-z][A-Za-z0-9_]*\))?\s*$)", value
                    )
                )
    return state if isinstance(state, str) else None, numbers


def constraint_sqlstate(error: BaseException) -> str | None:
    state, numbers = _diagnostics(error)
    if state in {"23505", "23503", "23514", "23502", "40P01", "55P03"}:
        return state
    # Specific native diagnostics win over broad SQLSTATE 23000/40001 wrappers.
    for code in (
        335544451,
        1205,
        3960,
        2627,
        2601,
        335544349,
        335544665,
        335544466,
        335544558,
        335544347,
        515,
        1222,
        335544345,
        335544510,
        335544336,
        547,
    ):
        if code in numbers:
            return _VENDORS[code]
    return state


def classify_database_error(error: BaseException) -> DatabaseFailure:
    if isinstance(error, StaleDataError):
        return DatabaseFailure(DatabaseErrorKind.VERSION)
    state = constraint_sqlstate(error)
    kind = _STATES.get(state or "", DatabaseErrorKind.UNKNOWN)
    if kind is DatabaseErrorKind.UNKNOWN and (
        (state is not None and state.startswith("08"))
        or isinstance(error, OSError)
        or (isinstance(error, DBAPIError) and error.connection_invalidated)
    ):
        kind = DatabaseErrorKind.UNAVAILABLE
    return DatabaseFailure(
        kind,
        state,
        kind
        in {
            DatabaseErrorKind.SERIALIZATION,
            DatabaseErrorKind.DEADLOCK,
            DatabaseErrorKind.LOCK_TIMEOUT,
            DatabaseErrorKind.UNAVAILABLE,
        },
    )


def translate_database_error(error: BaseException) -> DatabaseOperationError:
    return DatabaseOperationError(classify_database_error(error))


__all__ = [
    "DatabaseErrorKind",
    "DatabaseFailure",
    "DatabaseOperationError",
    "classify_database_error",
    "constraint_sqlstate",
    "translate_database_error",
]
