"""Explicit tenant predicates on every HR read, including aggregate counts."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from erp.modules.hr.infrastructure.attendance_models import AttendanceAssessmentModel
from erp.modules.hr.infrastructure.models import (
    EmployeeModel,
    MonthlyTimesheetModel,
    RawClockPunchModel,
    WorkScheduleModel,
)
from erp.platform.database import Database


def employee_view(row: EmployeeModel) -> dict[str, Any]:
    return {
        key: getattr(row, key)
        for key in (
            "company_id",
            "employee_id",
            "person_id",
            "registration_number",
            "legal_name",
            "hired_on",
            "terminated_on",
            "version",
        )
    }


class PostgresHrReader:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def employees(
        self, company_id: UUID, *, page: int, page_size: int, search: str
    ) -> dict[str, Any]:
        criteria = [EmployeeModel.company_id == company_id]
        if search.strip():
            escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            criteria.append(
                EmployeeModel.legal_name.ilike(f"%{escaped}%", escape="\\")
                | EmployeeModel.registration_number.ilike(f"%{escaped}%", escape="\\")
            )
        async with self._database.session() as session:
            total = await session.scalar(
                select(func.count()).select_from(EmployeeModel).where(*criteria)
            )
            rows = (
                await session.scalars(
                    select(EmployeeModel)
                    .where(*criteria)
                    .order_by(EmployeeModel.registration_number, EmployeeModel.employee_id)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
            return {
                "items": [employee_view(row) for row in rows],
                "total": total,
                "page": page,
                "page_size": page_size,
            }

    async def schedules(
        self, company_id: UUID, employee_id: UUID, start: date, end: date
    ) -> dict[str, Any]:
        async with self._database.session() as session:
            rows = (
                await session.scalars(
                    select(WorkScheduleModel)
                    .where(
                        WorkScheduleModel.company_id == company_id,
                        WorkScheduleModel.employee_id == employee_id,
                        WorkScheduleModel.work_date >= start,
                        WorkScheduleModel.work_date <= end,
                    )
                    .order_by(WorkScheduleModel.work_date)
                )
            ).all()
            return {"items": [{**row.snapshot, "version": row.version} for row in rows]}

    async def punches(
        self,
        company_id: UUID,
        employee_id: UUID,
        start: datetime,
        end: datetime,
        *,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        criteria = (
            RawClockPunchModel.company_id == company_id,
            RawClockPunchModel.employee_id == employee_id,
            RawClockPunchModel.occurred_at >= start,
            RawClockPunchModel.occurred_at < end,
        )
        async with self._database.session() as session:
            total = await session.scalar(
                select(func.count()).select_from(RawClockPunchModel).where(*criteria)
            )
            rows = (
                await session.scalars(
                    select(RawClockPunchModel)
                    .where(*criteria)
                    .order_by(
                        RawClockPunchModel.occurred_at,
                        RawClockPunchModel.rep_serial,
                        RawClockPunchModel.nsr,
                    )
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
            return {
                "items": [
                    {
                        key: getattr(row, key)
                        for key in ("employee_id", "rep_serial", "nsr", "occurred_at")
                    }
                    for row in rows
                ],
                "total": total,
                "page": page,
                "page_size": page_size,
            }

    async def period(
        self, company_id: UUID, employee_id: UUID, competence: date
    ) -> dict[str, Any] | None:
        async with self._database.session() as session:
            sheet = await session.get(MonthlyTimesheetModel, (company_id, employee_id, competence))
            if sheet is None:
                return None
            assessment = await session.get(
                AttendanceAssessmentModel, (company_id, employee_id, competence)
            )
            return {
                "company_id": company_id,
                "employee_id": employee_id,
                "competence": competence,
                "prepared_by": sheet.prepared_by,
                "adjusted_by": sheet.adjusted_by,
                "closed_by": sheet.closed_by,
                "version": sheet.version,
                # The HTTP read model intentionally excludes original marks; those require punch.read.
                "assessment": None if assessment is None else assessment.snapshot,
            }

    async def cockpit(self, company_id: UUID, competence: date) -> dict[str, Any]:
        async with self._database.session() as session:
            employees = await session.scalar(
                select(func.count())
                .select_from(EmployeeModel)
                .where(EmployeeModel.company_id == company_id)
            )
            sheets = (
                await session.scalars(
                    select(MonthlyTimesheetModel).where(
                        MonthlyTimesheetModel.company_id == company_id,
                        MonthlyTimesheetModel.competence == competence,
                    )
                )
            ).all()
            assessments = (
                await session.scalars(
                    select(AttendanceAssessmentModel).where(
                        AttendanceAssessmentModel.company_id == company_id,
                        AttendanceAssessmentModel.competence == competence,
                    )
                )
            ).all()
            return {
                "company_id": company_id,
                "competence": competence,
                "employees": employees,
                "assessed": len(sheets),
                "closed": sum(row.closed_by is not None for row in sheets),
                "blocking_occurrences": sum(
                    item["blocking"] for row in assessments for item in row.snapshot["occurrences"]
                ),
            }
