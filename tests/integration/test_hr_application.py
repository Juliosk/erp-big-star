"""Real PostgreSQL HR ingestion, attendance governance and atomic closure."""

import asyncio
import hashlib
from dataclasses import replace
from datetime import date, datetime, time
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx2 as httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.admin.contracts import CompanyAccessService, SecurityContext
from erp.modules.admin.domain import AuthenticatedPrincipal, AuthenticationLevel, Scope, ScopeType
from erp.modules.admin.infrastructure import PostgresCorporateDirectory
from erp.modules.hr.application.permissions import HrAuthorization, hr_permission_registry
from erp.modules.hr.application.ports import HrCommandMetadata
from erp.modules.hr.application.rep import CrcAlgorithm, RepBatch, RepKind, RepSource
from erp.modules.hr.application.service import HrApplicationService
from erp.modules.hr.domain import (
    Employee,
    NightExtensionPolicy,
    TimesheetSegregationError,
    WorkInterval,
    WorkSchedule,
)
from erp.modules.hr.domain.attendance_policy import (
    AttendancePolicy,
    TimeBankAgreement,
    TimeBankKind,
)
from erp.modules.hr.domain.persistence_errors import (
    HrConflictError,
    HrScopeError,
    HrVersionConflictError,
    ImmutableTimesheetError,
)
from erp.modules.hr.domain.time_attendance import PunchConflictError
from erp.modules.hr.infrastructure import (
    MonthlyTimesheetRepository,
    RawClockPunchRepository,
    RepImportModel,
)
from erp.modules.hr.infrastructure.afd import AfdParser
from erp.modules.hr.infrastructure.control_id import ControlIdApiAdapter, ControlIdPushAdapter
from erp.modules.hr.infrastructure.unit_of_work import PostgresHrUnitOfWork
from erp.platform.audit import AuditEvent, AuditEventModel, AuditService
from erp.platform.database import Database
from erp.platform.errors import ApplicationError
from erp.platform.messaging import MessageEnvelope
from erp.platform.outbox import OutboxEventModel, OutboxService
from tests.integration.test_hr_repository import DAY, HrFixture, hr_fixture
from tests.unit.modules.hr.afd_samples import WORKER, afd

pytestmark = pytest.mark.integration
COMPETENCE = DAY.replace(day=1)
ZONE = ZoneInfo("America/Sao_Paulo")


def metadata() -> HrCommandMetadata:
    return HrCommandMetadata(uuid4(), uuid4())


def context(company_id: UUID, *, actor_id: UUID | None = None) -> SecurityContext:
    return SecurityContext(
        AuthenticatedPrincipal(actor_id or uuid4(), uuid4(), AuthenticationLevel.LEVEL_3),
        frozenset(permission.code for permission in hr_permission_registry().all()),
        frozenset({Scope(ScopeType.COMPANY, company_id)}),
    )


def service(
    database: Database, *, outbox: OutboxService | None = None, audit: AuditService | None = None
) -> HrApplicationService:
    return HrApplicationService(
        PostgresHrUnitOfWork(database, outbox=outbox, audit=audit),
        HrAuthorization(CompanyAccessService(PostgresCorporateDirectory(database))),
    )


def source(company_id: UUID) -> RepSource:
    return RepSource(
        company_id,
        "REP-001",
        "00000000000000001",
        "12345678000190",
        RepKind.C,
        CrcAlgorithm.CCITT_FALSE,
    )


def policy(*, debit: bool = False) -> AttendancePolicy:
    return AttendancePolicy(
        "URBAN-2026-1",
        ZONE,
        bank=TimeBankAgreement(
            "ACT-2026", TimeBankKind.INDIVIDUAL_WRITTEN, DAY, date(2026, 12, 31), 6, debit
        ),
    )


def at(clock: str, *, tomorrow: bool = False) -> datetime:
    return datetime.combine(date(2026, 11, 1) if tomorrow else DAY, time.fromisoformat(clock), ZONE)


def marks(*clocks: str) -> tuple[tuple[int, datetime], ...]:
    return tuple((index, at(clock)) for index, clock in enumerate(clocks, start=1))


async def prepare(
    data: HrFixture,
    ctx: SecurityContext,
    *,
    clocks: tuple[str, ...] = ("08:00", "12:00", "13:00", "17:06"),
) -> tuple[HrApplicationService, RepBatch]:
    app = service(data.database)
    await app.bind_rep_employee(
        ctx,
        source(data.employee.company_id),
        data.employee.employee_id,
        WORKER,
        DAY,
        None,
        metadata(),
    )
    plan = WorkSchedule(
        data.employee.company_id,
        data.employee.employee_id,
        DAY,
        ZONE,
        (
            WorkInterval(at("08:00"), at("12:00")),
            WorkInterval(at("13:00"), at("17:00")),
        ),
    )
    await app.save_schedule(ctx, plan, metadata())
    batch = AfdParser().parse(
        afd(source(data.employee.company_id), marks(*clocks)), source(data.employee.company_id)
    )
    return app, batch


async def closure_counts(database: Database, company_id: UUID) -> tuple[int, int]:
    async with database.session() as session:
        audits = await session.scalar(
            select(func.count())
            .select_from(AuditEventModel)
            .where(
                AuditEventModel.company_id == company_id,
                AuditEventModel.operation == "TimePeriodClosed",
            )
        )
        events = await session.scalar(
            select(func.count())
            .select_from(OutboxEventModel)
            .where(
                OutboxEventModel.event_type == "TimePeriodClosed",
                OutboxEventModel.payload["company_id"].astext == str(company_id),
            )
        )
        return int(audits or 0), int(events or 0)


def test_complete_control_id_to_timesheet_closure_and_time_bank_is_atomic_and_idempotent() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, parsed = await prepare(data, ctx)

            def handle(request: httpx.Request) -> httpx.Response:
                return (
                    httpx.Response(200, json={"session": "test-session"})
                    if request.url.path == "/login.fcgi"
                    else httpx.Response(200, content=parsed.original)
                )

            async with httpx.MockTransport(handle) as transport:
                fetched = await ControlIdApiAdapter("https://rep.example", transport).download(
                    login="integration", password="test", source=parsed.source
                )
            imported = await app.ingest(ctx, data.employee.company_id, fetched, metadata())
            assert imported["inserted"] == 4
            pushed = ControlIdPushAdapter().parse(
                parsed.original, parsed.source, authenticated_rep_serial="REP-001"
            )
            assert (await app.ingest(ctx, data.employee.company_id, pushed, metadata()))[
                "replayed"
            ] == 4
            snapshot = await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
            )
            assert snapshot["days"][0]["balance_seconds"] == 360
            assert snapshot["bank_entries"][0]["expires_on"] == "2027-04-30"
            assert not any(item["blocking"] for item in snapshot["occurrences"])
            with pytest.raises(TimesheetSegregationError) as captured:
                await app.close_month(
                    ctx,
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    1,
                    metadata(),
                )
            assert captured.value.code == "SOD_VIOLATION"
            closer = context(data.employee.company_id)
            closed = await app.close_month(
                closer,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                1,
                metadata(),
            )
            assert closed.value.closed_by == closer.principal.user_id
            assert (
                await app.close_month(
                    closer,
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    2,
                    metadata(),
                )
                == closed
            )
            assert await closure_counts(data.database, data.employee.company_id) == (1, 1)
            bank = await app.time_bank(ctx, data.employee.company_id, data.employee.employee_id)
            assert len(bank) == 1
            assert bank[0]["seconds"] == 360
            async with data.database.session() as session:
                archive = await session.scalar(
                    select(RepImportModel).where(
                        RepImportModel.company_id == data.employee.company_id
                    )
                )
                assert archive is not None
                assert archive.original == parsed.original
                assert archive.sha256 == hashlib.sha256(parsed.original).hexdigest()

    asyncio.run(scenario())


class FailingOutbox(OutboxService):
    async def enqueue(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        *,
        headers: dict[str, Any] | None = None,
    ) -> UUID:
        await super().enqueue(session, envelope, headers=headers)
        raise RuntimeError("outbox failure after staging")


class FailingAudit(AuditService):
    async def record(self, session: AsyncSession, event: AuditEvent) -> UUID:
        await super().record(session, event)
        raise RuntimeError("audit failure after staging")


@pytest.mark.parametrize("failure", ["audit", "outbox"])
def test_failed_audit_or_outbox_rolls_back_closed_state_and_time_bank(failure: str) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx)
            await app.ingest(ctx, data.employee.company_id, batch, metadata())
            await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
            )
            broken = service(
                data.database,
                outbox=FailingOutbox() if failure == "outbox" else None,
                audit=FailingAudit() if failure == "audit" else None,
            )
            with pytest.raises(RuntimeError, match="failure after staging"):
                await broken.close_month(
                    context(data.employee.company_id),
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    1,
                    metadata(),
                )
            async with data.database.session() as session:
                current = await MonthlyTimesheetRepository(
                    session, company_id=data.employee.company_id
                ).get(data.employee.employee_id, COMPETENCE)
                assert current is not None
                assert current.version == 1
                assert current.value.closed_by is None
            assert (
                await app.time_bank(ctx, data.employee.company_id, data.employee.employee_id) == ()
            )
            assert await closure_counts(data.database, data.employee.company_id) == (0, 0)

    asyncio.run(scenario())


def test_nsr_conflict_rolls_back_new_marks_archive_and_audit_for_the_entire_batch() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx)
            await app.ingest(ctx, data.employee.company_id, batch, metadata())
            changed = AfdParser().parse(
                afd(batch.source, ((5, at("18:00")), (7, at("20:00")))), batch.source
            )
            await app.ingest(ctx, data.employee.company_id, changed, metadata())
            conflicting = AfdParser().parse(
                afd(batch.source, ((6, at("19:00")), (7, at("20:01")))), batch.source
            )
            with pytest.raises(PunchConflictError):
                await app.ingest(ctx, data.employee.company_id, conflicting, metadata())
            async with data.database.session() as session:
                assert (
                    await RawClockPunchRepository(session, company_id=data.employee.company_id).get(
                        "REP-001", 6
                    )
                    is None
                )
                archives = await session.scalar(
                    select(func.count())
                    .select_from(RepImportModel)
                    .where(RepImportModel.company_id == data.employee.company_id)
                )
                assert archives == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["denied", "company", "unbound"])
def test_ingestion_is_default_deny_and_cannot_cross_company_or_invent_bindings(kind: str) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx)
            if kind == "denied":
                with pytest.raises(ApplicationError) as captured:
                    await app.ingest(
                        replace(ctx, permissions=frozenset()),
                        data.employee.company_id,
                        batch,
                        metadata(),
                    )
                assert captured.value.status_code == 403
            elif kind == "company":
                with pytest.raises(HrScopeError):
                    await app.ingest(
                        ctx,
                        data.employee.company_id,
                        replace(batch, source=source(data.other_company)),
                        metadata(),
                    )
            else:
                unbound = AfdParser().parse(
                    afd(batch.source, marks("08:00", "17:00"), worker="98765432100"), batch.source
                )
                with pytest.raises(HrConflictError, match="binding"):
                    await app.ingest(ctx, data.employee.company_id, unbound, metadata())
            async with data.database.session() as session:
                assert (
                    await RawClockPunchRepository(session, company_id=data.employee.company_id).get(
                        "REP-001", 1
                    )
                    is None
                )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("clocks", "debit", "expected_code", "seconds"),
    [
        (("07:55", "12:00", "13:00", "17:05"), False, "TOLERANCE_APPLIED", 0),
        (("08:06", "12:00", "13:00", "17:00"), False, "BANK_DEBIT_REVIEW", -360),
        (("08:06", "12:00", "13:00", "17:00"), True, "SHORTFALL_DETECTED", -360),
        (("08:00", "12:00", "13:00"), False, "INCOMPLETE_OR_AMBIGUOUS_MARKS", None),
    ],
)
def test_clt_occurrences_and_agreement_control_the_time_bank(
    clocks: tuple[str, ...], debit: bool, expected_code: str, seconds: int | None
) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx, clocks=clocks)
            await app.ingest(ctx, data.employee.company_id, batch, metadata())
            snapshot = await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(debit=debit),
                metadata(),
            )
            assert expected_code in {item["code"] for item in snapshot["occurrences"]}
            if seconds is not None:
                assert snapshot["days"][0]["balance_seconds"] == seconds
            assert (
                await app.time_bank(ctx, data.employee.company_id, data.employee.employee_id) == ()
            )

    asyncio.run(scenario())


def test_night_shift_requires_a_valid_boundary_and_an_audited_extension_policy() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app = service(data.database)
            src = source(data.employee.company_id)
            await app.bind_rep_employee(
                ctx, src, data.employee.employee_id, WORKER, DAY, None, metadata()
            )
            plan = WorkSchedule(
                data.employee.company_id,
                data.employee.employee_id,
                DAY,
                ZONE,
                (WorkInterval(at("22:00"), at("06:00", tomorrow=True)),),
            )
            await app.save_schedule(ctx, plan, metadata())
            batch = AfdParser().parse(
                afd(src, ((1, at("22:00")), (2, at("06:00", tomorrow=True)))), src
            )
            await app.ingest(ctx, data.employee.company_id, batch, metadata())
            night = replace(policy(), day_boundary=time(12))
            invalid_boundary = await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
            )
            assert "SCHEDULE_CROSSES_DAY_BOUNDARY" in {
                item["code"] for item in invalid_boundary["occurrences"]
            }
            snapshot = await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                night,
                metadata(),
                expected_version=1,
            )
            assert "NIGHT_EXTENSION_REVIEW" in {item["code"] for item in snapshot["occurrences"]}
            snapshot = await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                replace(
                    night,
                    night_extension=NightExtensionPolicy.APPLY,
                    night_justification="Approved urban night shift policy",
                ),
                metadata(),
                expected_version=2,
            )
            assert snapshot["days"][0]["night_seconds"] == 8 * 3600
            assert snapshot["days"][0]["night_equivalent_seconds"] == "230400/7"
            assert (
                await app.close_month(
                    context(data.employee.company_id),
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    3,
                    metadata(),
                )
            ).version == 4

    asyncio.run(scenario())


def test_changed_sources_require_reassessment_and_late_original_marks_are_preserved() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx)
            await app.ingest(ctx, data.employee.company_id, batch, metadata())
            await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
            )
            employee = await app.employee(ctx, data.employee.company_id, data.employee.employee_id)
            assert employee is not None
            await app.save_employee(
                ctx, replace(employee.value, legal_name="Updated"), metadata(), expected_version=1
            )
            with pytest.raises(HrConflictError, match="reassessment"):
                await app.close_month(
                    context(data.employee.company_id),
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    1,
                    metadata(),
                )
            await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
                expected_version=1,
            )
            await app.close_month(
                context(data.employee.company_id),
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                2,
                metadata(),
            )
            late = AfdParser().parse(afd(batch.source, ((5, at("18:00")),)), batch.source)
            assert (await app.ingest(ctx, data.employee.company_id, late, metadata()))[
                "late_employee_ids"
            ] == [str(data.employee.employee_id)]
            with pytest.raises(ImmutableTimesheetError):
                await app.assess_month(
                    ctx,
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    policy(),
                    metadata(),
                    expected_version=3,
                )

    asyncio.run(scenario())


def test_concurrent_closers_create_one_outbox_event_and_one_bank_posting() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx)
            await app.ingest(ctx, data.employee.company_id, batch, metadata())
            await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                policy(),
                metadata(),
            )

            async def close() -> bool:
                try:
                    await app.close_month(
                        context(data.employee.company_id),
                        data.employee.company_id,
                        data.employee.employee_id,
                        COMPETENCE,
                        1,
                        metadata(),
                    )
                    return True
                except HrVersionConflictError:
                    return False

            assert sorted(await asyncio.wait_for(asyncio.gather(close(), close()), 20)) == [
                False,
                True,
            ]
            assert await closure_counts(data.database, data.employee.company_id) == (1, 1)
            assert (
                len(await app.time_bank(ctx, data.employee.company_id, data.employee.employee_id))
                == 1
            )

    asyncio.run(scenario())


def test_employee_admission_and_schedule_changes_use_application_transactions() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app = service(data.database)
            employee = Employee(
                data.employee.company_id, uuid4(), uuid4(), "APP-002", "New Employee", DAY
            )
            assert (await app.save_employee(ctx, employee, metadata())).version == 1
            assert (
                await app.save_employee(
                    ctx, employee.terminate(DAY), metadata(), expected_version=1
                )
            ).version == 2
            assert await app.employee(ctx, data.employee.company_id, uuid4()) is None
            plan = WorkSchedule(data.employee.company_id, employee.employee_id, DAY, ZONE, ())
            await app.save_schedule(ctx, plan, metadata())
            assert (await app.save_schedule(ctx, plan, metadata(), expected_version=1)).version == 2
            with pytest.raises(ApplicationError) as captured:
                await app.employee(ctx, data.other_company, employee.employee_id)
            assert captured.value.status_code == 404

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "condition", ["missing_schedule", "expired_agreement", "daily_limit", "no_agreement"]
)
def test_missing_sources_and_bank_policies_produce_explainable_occurrences(condition: str) -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app = service(data.database)
            selected = policy()
            if condition == "missing_schedule":
                expected = "MISSING_SCHEDULE"
            else:
                app, batch = await prepare(
                    data,
                    ctx,
                    clocks=("08:00", "12:00", "13:00", "20:00")
                    if condition == "daily_limit"
                    else ("08:00", "12:00", "13:00", "17:06"),
                )
                await app.ingest(ctx, data.employee.company_id, batch, metadata())
                if condition == "expired_agreement":
                    assert selected.bank is not None
                    selected = replace(
                        selected, bank=replace(selected.bank, valid_from=date(2026, 11, 1))
                    )
                    expected = "BANK_AGREEMENT_OUT_OF_VALIDITY"
                elif condition == "daily_limit":
                    expected = "BANK_DAILY_LIMIT_REVIEW"
                else:
                    selected = replace(selected, bank=None)
                    expected = "BALANCE_WITHOUT_BANK_AGREEMENT"
            result = await app.assess_month(
                ctx,
                data.employee.company_id,
                data.employee.employee_id,
                COMPETENCE,
                selected,
                metadata(),
            )
            assert expected in {item["code"] for item in result["occurrences"]}
            assert result["bank_entries"] == []
            if condition == "no_agreement":
                await app.close_month(
                    context(data.employee.company_id),
                    data.employee.company_id,
                    data.employee.employee_id,
                    COMPETENCE,
                    1,
                    metadata(),
                )
                assert (
                    await app.time_bank(ctx, data.employee.company_id, data.employee.employee_id)
                    == ()
                )

    asyncio.run(scenario())


def test_bindings_are_idempotent_and_reject_overlapping_employments() -> None:
    async def scenario() -> None:
        async with hr_fixture() as data:
            ctx = context(data.employee.company_id)
            app, batch = await prepare(data, ctx)
            assert not await app.bind_rep_employee(
                ctx, batch.source, data.employee.employee_id, WORKER, DAY, None, metadata()
            )
            other = replace(data.employee, employee_id=uuid4(), registration_number="OTHER")
            await app.save_employee(ctx, other, metadata())
            with pytest.raises(HrConflictError, match="overlap"):
                await app.bind_rep_employee(
                    ctx, batch.source, other.employee_id, WORKER, DAY, None, metadata()
                )
            with pytest.raises(ValueError, match="11-digit"):
                await app.bind_rep_employee(
                    ctx, batch.source, other.employee_id, "bad", DAY, None, metadata()
                )
            with pytest.raises(HrConflictError, match="validity"):
                await app.bind_rep_employee(
                    ctx, batch.source, other.employee_id, WORKER, date(2026, 1, 1), None, metadata()
                )

    asyncio.run(scenario())
