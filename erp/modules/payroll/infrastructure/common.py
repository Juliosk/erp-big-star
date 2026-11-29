"""Persistence errors and tenant guards; never create or end a transaction."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from erp.modules.payroll.domain.errors import (
    ImmutablePayrollError,
    PayrollConflictError,
    PayrollError,
    PayrollScopeError,
    PayrollVersionConflictError,
)
from erp.modules.payroll.domain.values import identity, integer
from erp.platform.database.errors import constraint_sqlstate


def scope(expected: UUID, actual: UUID) -> None:
    identity(actual)
    if expected != actual:
        raise PayrollScopeError("Payroll record belongs to another company.")


def pagination(limit: int, offset: int) -> None:
    integer(limit, minimum=1, maximum=100)
    integer(offset)


def changed(value: object | None) -> None:
    if value is None:
        raise PayrollVersionConflictError("The record is absent or its version has changed.")


@asynccontextmanager
async def constraints(*, versioned: bool = False) -> AsyncIterator[None]:
    try:
        yield
    except IntegrityError as error:
        if "payroll_immutable" in str(error.orig):
            raise ImmutablePayrollError("Payroll evidence is immutable.") from error
        if versioned and constraint_sqlstate(error) == "23505":
            raise PayrollVersionConflictError("The payroll revision has changed.") from error
        raise PayrollConflictError(
            "Payroll uniqueness or referential integrity conflict."
        ) from error


def advancing(candidate: int, expected: int) -> None:
    integer(expected, minimum=1)
    if candidate <= expected:
        raise PayrollError("The candidate version must advance the expected revision.")


__all__ = ["advancing", "changed", "constraints", "pagination", "scope"]
