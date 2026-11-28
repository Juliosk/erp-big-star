"""M20 persistence, tenant boundaries and real PostgreSQL contention."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone, tzinfo
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.admin.domain import Company, EconomicGroup
from erp.modules.admin.infrastructure import CompanyRepository, EconomicGroupRepository
from erp.modules.hr.domain import (
    AttendanceCalculator,
    Employee,
    MonthlyTimesheet,
    RawClockPunch,
    WorkInterval,
    WorkSchedule,
)
from erp.modules.hr.domain.persistence_errors import (
    HrConflictError,
    HrScopeError,
    HrVersionConflictError,
    ImmutableTimesheetError,
)
from erp.modules.hr.domain.time_attendance import PunchConflictError
from erp.modules.hr.infrastructure import (
    EmployeeRepository,
    MonthlyTimesheetRepository,
    RawClockPunchRepository,
    WorkScheduleRepository,
)
from erp.platform.config import get_settings
from erp.platform.database import Database
from tests.integration.test_procurement_supplier_repository import _cnpj

pytestmark = pytest.mark.integration
DAY = date(2026, 10, 31)


class CustomZone(tzinfo):
    def utcoffset(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return "custom"


@dataclass(frozen=True)
class HrFixture:
    database: Database
    employee: Employee
    other_company: UUID

    def schedule(self) -> WorkSchedule:
        zone = ZoneInfo("America/Sao_Paulo")
        return WorkSchedule(
            self.employee.company_id,
            self.employee.employee_id,
            DAY,
            zone,
            (
                WorkInterval(
                    datetime(2026, 10, 31, 8, tzinfo=zone), datetime(2026, 10, 31, 17, tzinfo=zone)
                ),
            ),
        )

    def punches(self) -> tuple[RawClockPunch, ...]:
        interval = self.schedule().intervals[0]
        return tuple(
            RawClockPunch(
                self.employee.company_id, self.employee.employee_id, "REP-TEST", nsr, stamp
            )
            for nsr, stamp in enumerate((interval.start, interval.end), start=1)
        )

    def sheet(self) -> MonthlyTimesheet:
        day = AttendanceCalculator().calculate(self.schedule(), self.punches())
        return MonthlyTimesheet(
            self.employee, DAY.replace(day=1), (day,), uuid4(), frozenset({uuid4()})
        )


@asynccontextmanager
async def hr_fixture() -> AsyncIterator[HrFixture]:
    """Committed corporate identities support independent concurrent transactions."""
    database = Database(get_settings())
    group = EconomicGroup.create(code=uuid4().hex[:20], name="HR integration")
    companies = tuple(
        Company.create(
            group_id=group.id,
            code=uuid4().hex[:20],
            legal_name="HR Test",
            trade_name=None,
            tax_id=_cnpj(),
            timezone="America/Sao_Paulo",
        )
        for _ in range(2)
    )
    employee = Employee(companies[0].id, uuid4(), uuid4(), "001", "Test Employee", DAY)
    try:
        async with database.session() as session, session.begin():
            actor = uuid4()
            await EconomicGroupRepository().add(session, group, actor_id=actor)
            for company in companies:
                await CompanyRepository().add(session, company, actor_id=actor)
            await EmployeeRepository(session, company_id=employee.company_id).add(employee)
        yield HrFixture(database, employee, companies[1].id)
    finally:
        # Immutable test evidence is retained in the disposable test database.
        await database.dispose()


@asynccontextmanager
async def rolled_back(database: Database) -> AsyncIterator[AsyncSession]:
    async with database.session() as session:
        transaction = await session.begin()
        try:
            yield session
        finally:
            await transaction.rollback()


def test_hr_round_trips_and_closure_freezes_employment_schedule_and_original_marks() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            employees = EmployeeRepository(session, company_id=data.employee.company_id)
            schedules = WorkScheduleRepository(session, company_id=data.employee.company_id)
            punches = RawClockPunchRepository(session, company_id=data.employee.company_id)
            sheets = MonthlyTimesheetRepository(session, company_id=data.employee.company_id)
            assert (await employees.get(data.employee.employee_id)).value == data.employee  # type: ignore[union-attr]
            plan = data.schedule()
            assert (await schedules.add(plan)).version == 1
            assert (await schedules.get(plan.employee_id, DAY)).value == plan  # type: ignore[union-attr]
            for mark in data.punches():
                assert await punches.add(mark)
            sheet = data.sheet()
            assert (await sheets.add(sheet)).version == 1
            closer = uuid4()
            closed = sheet.close(closer)
            assert (await sheets.save(closed, expected_version=1)).version == 2
            await employees.save(
                replace(data.employee, legal_name="Updated name"), expected_version=1
            )
            fixed = replace(plan, zone=timezone(timedelta(hours=-3)))
            assert (await schedules.save(fixed, expected_version=1)).version == 2
            with pytest.raises(HrVersionConflictError):
                await schedules.save(plan, expected_version=1)
            assert (await schedules.get(plan.employee_id, DAY)).value == fixed  # type: ignore[union-attr]
            restored = await sheets.get(data.employee.employee_id, sheet.competence)
            assert restored is not None
            assert restored.value == closed
            assert restored.version == 2
            with pytest.raises(ImmutableTimesheetError):
                await sheets.save(closed, expected_version=2)

    asyncio.run(scenario())


def test_raw_punch_deduplication_conflict_and_half_open_queries() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            repository = RawClockPunchRepository(session, company_id=data.employee.company_id)
            first, last = data.punches()
            assert await repository.add(first)
            assert not await repository.add(first)
            with pytest.raises(PunchConflictError):
                await repository.add(
                    replace(first, occurred_at=first.occurred_at + timedelta(seconds=1))
                )
            assert await repository.add(last)
            assert await repository.list(
                first.employee_id, start=first.occurred_at, end=last.occurred_at
            ) == (first,)
            assert (
                await repository.list(uuid4(), start=first.occurred_at, end=last.occurred_at) == ()
            )
            assert await repository.get(first.rep_serial, 999) is None
            with pytest.raises(ValueError, match="period"):
                await repository.list(
                    first.employee_id, start=last.occurred_at, end=first.occurred_at
                )

    asyncio.run(scenario())


def test_all_repositories_enforce_company_boundaries_on_reads_and_writes() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            employee, plan, sheet = data.employee, data.schedule(), data.sheet()
            foreign_employees = EmployeeRepository(session, company_id=data.other_company)
            foreign_schedules = WorkScheduleRepository(session, company_id=data.other_company)
            foreign_punches = RawClockPunchRepository(session, company_id=data.other_company)
            foreign_sheets = MonthlyTimesheetRepository(session, company_id=data.other_company)
            await WorkScheduleRepository(session, company_id=employee.company_id).add(plan)
            for mark in data.punches():
                await RawClockPunchRepository(session, company_id=employee.company_id).add(mark)
            await MonthlyTimesheetRepository(session, company_id=employee.company_id).add(sheet)
            assert await foreign_employees.get(employee.employee_id) is None
            assert await foreign_schedules.get(employee.employee_id, DAY) is None
            assert await foreign_sheets.get(employee.employee_id, sheet.competence) is None
            assert await foreign_punches.get("REP-TEST", 1) is None
            assert (
                await foreign_punches.list(
                    employee.employee_id,
                    start=data.punches()[0].occurred_at,
                    end=data.punches()[-1].occurred_at,
                )
                == ()
            )
            with pytest.raises(HrScopeError):
                await foreign_employees.add(employee)
            with pytest.raises(HrScopeError):
                await foreign_employees.save(employee, expected_version=1)
            with pytest.raises(HrScopeError):
                await foreign_schedules.add(plan)
            with pytest.raises(HrScopeError):
                await foreign_schedules.save(plan, expected_version=1)
            with pytest.raises(HrScopeError):
                await foreign_punches.add(data.punches()[0])
            with pytest.raises(HrScopeError):
                await foreign_sheets.add(sheet)
            with pytest.raises(HrScopeError):
                await foreign_sheets.save(sheet, expected_version=1)
            # A forged company on the aggregate cannot update the original tenant.
            with pytest.raises(HrVersionConflictError):
                await foreign_employees.save(
                    replace(employee, company_id=data.other_company), expected_version=1
                )
            with pytest.raises(HrVersionConflictError):
                await foreign_schedules.save(
                    replace(plan, company_id=data.other_company), expected_version=1
                )
            with pytest.raises(HrVersionConflictError):
                await foreign_sheets.save(
                    MonthlyTimesheet(
                        replace(employee, company_id=data.other_company),
                        sheet.competence,
                        (),
                        uuid4(),
                    ),
                    expected_version=1,
                )

    asyncio.run(scenario())


def test_registration_and_rep_identity_are_tenant_local_and_fk_is_composite() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            first = data.employee
            second = replace(first, company_id=data.other_company)
            await EmployeeRepository(session, company_id=second.company_id).add(second)
            for employee in (first, second):
                mark = replace(data.punches()[0], company_id=employee.company_id)
                assert await RawClockPunchRepository(session, company_id=employee.company_id).add(
                    mark
                )
            async with session.begin_nested() as savepoint:
                with pytest.raises(HrConflictError):
                    await EmployeeRepository(session, company_id=first.company_id).add(
                        replace(first, employee_id=uuid4())
                    )
                await savepoint.rollback()
            async with session.begin_nested() as savepoint:
                with pytest.raises(HrConflictError):
                    await RawClockPunchRepository(session, company_id=first.company_id).add(
                        replace(data.punches()[0], nsr=99, employee_id=uuid4())
                    )
                await savepoint.rollback()

    asyncio.run(scenario())


def test_invalid_scope_version_zone_and_conflicting_registration_updates_are_rejected() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            with pytest.raises(ValueError, match="company UUID"):
                EmployeeRepository(session, company_id=UUID(int=0))
            employees = EmployeeRepository(session, company_id=data.employee.company_id)
            with pytest.raises(ValueError, match="expected version"):
                await employees.save(data.employee, expected_version=0)
            schedules = WorkScheduleRepository(session, company_id=data.employee.company_id)
            with pytest.raises(ValueError, match="IANA zone"):
                await schedules.add(replace(data.schedule(), intervals=(), zone=CustomZone()))
            second = replace(data.employee, employee_id=uuid4(), registration_number="002")
            await employees.add(second)
            async with session.begin_nested() as savepoint:
                with pytest.raises(HrConflictError, match="registration conflicts"):
                    await employees.save(
                        replace(second, registration_number="001"), expected_version=1
                    )
                await savepoint.rollback()
            restored = await employees.get(second.employee_id)
            assert restored is not None
            assert restored.version == 1
            assert restored.value == second

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE hr.raw_clock_punch SET nsr = nsr + 100 WHERE company_id = :company",
        "DELETE FROM hr.raw_clock_punch WHERE company_id = :company",
        "TRUNCATE hr.raw_clock_punch",
    ],
)
def test_postgresql_rejects_mutation_of_raw_punch_evidence(sql: str) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            repository = RawClockPunchRepository(session, company_id=data.employee.company_id)
            first = data.punches()[0]
            await repository.add(first)
            async with session.begin_nested() as savepoint:
                with pytest.raises(IntegrityError):
                    await session.execute(text(sql), {"company": data.employee.company_id})
                await savepoint.rollback()
            assert await repository.get(first.rep_serial, first.nsr) == first

    asyncio.run(scenario())


def test_monthly_evidence_and_author_history_cannot_be_fabricated_or_discarded() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            repository = MonthlyTimesheetRepository(session, company_id=data.employee.company_id)
            sheet = data.sheet()
            with pytest.raises(PunchConflictError):
                await repository.add(sheet)
            for mark in data.punches():
                await RawClockPunchRepository(session, company_id=mark.company_id).add(mark)
            await repository.add(sheet)
            with pytest.raises(HrConflictError, match="authors"):
                await repository.save(replace(sheet, adjusted_by=frozenset()), expected_version=1)
            changed = replace(sheet, adjusted_by=sheet.adjusted_by | {uuid4()})
            assert (await repository.save(changed, expected_version=1)).version == 2
            with pytest.raises(HrVersionConflictError):
                await repository.save(changed, expected_version=1)

    asyncio.run(scenario())


def test_closed_timesheet_is_immutable_and_sod_is_enforced_in_postgresql() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data, rolled_back(data.database) as session:
            repository = MonthlyTimesheetRepository(session, company_id=data.employee.company_id)
            sheet = replace(data.sheet(), days=())
            await repository.add(sheet)
            for actor in (sheet.prepared_by, next(iter(sheet.adjusted_by))):
                async with session.begin_nested() as savepoint:
                    with pytest.raises(IntegrityError):
                        await session.execute(
                            text(
                                "UPDATE hr.monthly_timesheet SET closed_by=:actor, version=version+1 "
                                "WHERE company_id=:company"
                            ),
                            {"actor": actor, "company": data.employee.company_id},
                        )
                    await savepoint.rollback()
            # Domain close is complete with the single employment day and persisted raw evidence.
            for mark in data.punches():
                await RawClockPunchRepository(session, company_id=mark.company_id).add(mark)
            complete = replace(
                data.sheet(), prepared_by=sheet.prepared_by, adjusted_by=sheet.adjusted_by
            )
            await repository.save(complete.close(uuid4()), expected_version=1)
            for sql in (
                "UPDATE hr.monthly_timesheet SET version=version+1 WHERE company_id=:company",
                "DELETE FROM hr.monthly_timesheet WHERE company_id=:company",
                "TRUNCATE hr.monthly_timesheet CASCADE",
            ):
                async with session.begin_nested() as savepoint:
                    with pytest.raises(IntegrityError):
                        await session.execute(text(sql), {"company": data.employee.company_id})
                    await savepoint.rollback()

    asyncio.run(scenario())


def test_concurrent_updates_have_one_version_winner() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            barrier = asyncio.Barrier(2)

            async def save(name: str) -> int | HrVersionConflictError:
                try:
                    async with data.database.session() as session, session.begin():
                        repository = EmployeeRepository(
                            session, company_id=data.employee.company_id
                        )
                        current = await repository.get(data.employee.employee_id)
                        assert current is not None
                        await asyncio.wait_for(barrier.wait(), 10)
                        return (
                            await repository.save(
                                replace(current.value, legal_name=name),
                                expected_version=current.version,
                            )
                        ).version
                except HrVersionConflictError as error:
                    return error

            results = await asyncio.wait_for(asyncio.gather(save("A"), save("B")), 20)
            assert sum(result == 2 for result in results) == 1
            assert sum(isinstance(result, HrVersionConflictError) for result in results) == 1

    asyncio.run(scenario())


def test_concurrent_replays_insert_exactly_one_punch_and_preserve_the_transaction() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            barrier = asyncio.Barrier(2)
            mark = data.punches()[0]

            async def ingest() -> bool:
                async with data.database.session() as session, session.begin():
                    await asyncio.wait_for(barrier.wait(), 10)
                    return await RawClockPunchRepository(session, company_id=mark.company_id).add(
                        mark
                    )

            results = await asyncio.wait_for(asyncio.gather(ingest(), ingest()), 20)
            assert sorted(results) == [False, True]
            async with data.database.session() as session:
                assert (
                    await RawClockPunchRepository(session, company_id=mark.company_id).get(
                        mark.rep_serial, mark.nsr
                    )
                    == mark
                )

    asyncio.run(scenario())


def test_caller_rollback_reverts_aggregates_and_raw_evidence_atomically() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            async with rolled_back(data.database) as session:
                await WorkScheduleRepository(session, company_id=data.employee.company_id).add(
                    data.schedule()
                )
                for mark in data.punches():
                    await RawClockPunchRepository(session, company_id=mark.company_id).add(mark)
                await MonthlyTimesheetRepository(session, company_id=data.employee.company_id).add(
                    data.sheet()
                )
            async with data.database.session() as session:
                assert (
                    await WorkScheduleRepository(session, company_id=data.employee.company_id).get(
                        data.employee.employee_id, DAY
                    )
                    is None
                )
                assert (
                    await RawClockPunchRepository(session, company_id=data.employee.company_id).get(
                        "REP-TEST", 1
                    )
                    is None
                )
                assert (
                    await MonthlyTimesheetRepository(
                        session, company_id=data.employee.company_id
                    ).get(data.employee.employee_id, DAY.replace(day=1))
                    is None
                )

    asyncio.run(scenario())
