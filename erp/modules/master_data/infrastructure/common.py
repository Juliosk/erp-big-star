"""Persistence guards without owning the caller's transaction."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from erp.modules.master_data.domain import (
    MasterDataConflictError,
    MasterDataError,
    MasterDataScopeError,
    MasterDataVersionConflictError,
)
from erp.modules.master_data.domain.validation import identity, version


def scope(company_id: UUID, entity_company_id: UUID, actor_id: UUID) -> None:
    identity(actor_id)
    if company_id != entity_company_id:
        raise MasterDataScopeError("The aggregate belongs to another company.")


def pagination(limit: int, offset: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise MasterDataError("limit must be between 1 and 100.")
    if type(offset) is not int or offset < 0:
        raise MasterDataError("offset must be a nonnegative integer.")


def advancing(candidate_version: int, expected_version: int) -> None:
    version(expected_version)
    if candidate_version <= expected_version:
        raise MasterDataError("The aggregate version must be newer than expected_version.")


def changed(identifier: UUID | None) -> None:
    if identifier is None:
        raise MasterDataVersionConflictError("The record is absent or its version has changed.")


@asynccontextmanager
async def constraints() -> AsyncIterator[None]:
    try:
        yield
    except IntegrityError as error:
        # Neither identifiers, document numbers nor bank/PIX data enter public errors.
        raise MasterDataConflictError(
            "MDM uniqueness or referential integrity conflict."
        ) from error


__all__ = ["advancing", "changed", "constraints", "pagination", "scope"]
