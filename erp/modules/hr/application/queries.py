"""Authorized HR read models, independent of HTTP and persistence frameworks."""

from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID

from erp.modules.admin.contracts import SecurityContext
from erp.modules.hr.application.permissions import (
    HR_EMPLOYEE_READ,
    HR_TIME_PERIOD_READ,
    HR_TIME_PUNCH_READ,
    HrAuthorization,
)


class HrReader(Protocol):
    async def employees(
        self, company_id: UUID, *, page: int, page_size: int, search: str
    ) -> dict[str, Any]: ...

    async def schedules(
        self, company_id: UUID, employee_id: UUID, start: date, end: date
    ) -> dict[str, Any]: ...

    async def punches(
        self,
        company_id: UUID,
        employee_id: UUID,
        start: datetime,
        end: datetime,
        *,
        page: int,
        page_size: int,
    ) -> dict[str, Any]: ...

    async def period(
        self, company_id: UUID, employee_id: UUID, competence: date
    ) -> dict[str, Any] | None: ...

    async def cockpit(self, company_id: UUID, competence: date) -> dict[str, Any]: ...


class HrQueryService:
    def __init__(self, reader: HrReader, authorization: HrAuthorization) -> None:
        self._reader, self._authorization = reader, authorization

    async def employees(
        self,
        context: SecurityContext,
        company_id: UUID,
        *,
        page: int = 1,
        page_size: int = 25,
        search: str = "",
    ) -> dict[str, Any]:
        await self._authorization.require(context, company_id, HR_EMPLOYEE_READ)
        _page(page, page_size)
        return await self._reader.employees(
            company_id, page=page, page_size=page_size, search=search
        )

    async def schedules(
        self,
        context: SecurityContext,
        company_id: UUID,
        employee_id: UUID,
        start: date,
        end: date,
    ) -> dict[str, Any]:
        await self._authorization.require(context, company_id, HR_EMPLOYEE_READ)
        if not 0 <= (end - start).days <= 366:
            raise ValueError("A schedule query is limited to 367 ordered dates.")
        return await self._reader.schedules(company_id, employee_id, start, end)

    async def punches(
        self,
        context: SecurityContext,
        company_id: UUID,
        employee_id: UUID,
        start: datetime,
        end: datetime,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        await self._authorization.require(context, company_id, HR_TIME_PUNCH_READ)
        _page(page, page_size)
        if (
            start.utcoffset() is None
            or end.utcoffset() is None
            or not 0 < (end - start).total_seconds() <= 367 * 86400
        ):
            raise ValueError("An aware, ordered punch range of at most 367 days is required.")
        return await self._reader.punches(
            company_id, employee_id, start, end, page=page, page_size=page_size
        )

    async def period(
        self, context: SecurityContext, company_id: UUID, employee_id: UUID, competence: date
    ) -> dict[str, Any] | None:
        await self._authorization.require(context, company_id, HR_TIME_PERIOD_READ)
        _competence(competence)
        return await self._reader.period(company_id, employee_id, competence)

    async def cockpit(
        self, context: SecurityContext, company_id: UUID, competence: date
    ) -> dict[str, Any]:
        await self._authorization.require(context, company_id, HR_EMPLOYEE_READ)
        await self._authorization.require(context, company_id, HR_TIME_PERIOD_READ)
        _competence(competence)
        return await self._reader.cockpit(company_id, competence)


def _page(page: int, page_size: int) -> None:
    if not 1 <= page <= 100_000 or not 1 <= page_size <= 100:
        raise ValueError("Invalid pagination.")


def _competence(value: date) -> None:
    if value.day != 1:
        raise ValueError("A competence must start on the first day of the month.")
