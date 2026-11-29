"""Real HR -> governed payroll -> M12 requests, rollback, SoD and banking freshness."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal as D
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from erp.apps.api.payroll_composition import (
    PayrollDirectoryAdapter,
    PayrollRuntime,
    compose_payroll,
)
from erp.modules.admin.contracts import SecurityContext
from erp.modules.finance.infrastructure.payroll_request import PayrollTreasuryConsumer
from erp.modules.hr.contracts import PayrollAttendanceAllocation
from erp.modules.master_data.domain import (
    BankAccount,
    BankAccountType,
    BankCoordinates,
    BusinessPartner,
    PartnerRole,
    PixKey,
    PixKeyKind,
    TaxIdentity,
    TaxIdentityKind,
    TaxRegime,
)
from erp.modules.master_data.infrastructure import BankAccountRepository, BusinessPartnerRepository
from erp.modules.payroll.application.batches import PayrollBatchService, PeriodCalculation
from erp.modules.payroll.application.commands import PayrollCommands
from erp.modules.payroll.application.operations import PayrollMetadata
from erp.modules.payroll.application.permissions import payroll_permission_registry
from erp.modules.payroll.domain import PayrollPolicy, RubricCatalog, brazil_2026, standard_rubrics
from erp.modules.payroll.domain.errors import (
    PayrollConflictError,
    PayrollSodError,
    PayrollStateError,
    PayrollVersionConflictError,
)
from erp.modules.payroll.infrastructure.operation_models import PaymentHandoffModel
from erp.modules.payroll.infrastructure.unit_of_work import PostgresPayrollUnitOfWork
from erp.platform.audit import AuditEventModel
from erp.platform.messaging import MessageEnvelope
from erp.platform.outbox import OutboxEventModel
from tests.integration.test_hr_application import (
    COMPETENCE,
    FailingOutbox,
    policy,
    prepare,
)
from tests.integration.test_hr_application import (
    context as hr_context,
)
from tests.integration.test_hr_application import (
    metadata as hr_metadata,
)
from tests.integration.test_hr_repository import HrFixture
from tests.integration.test_payroll_repository import payroll_fixture

pytestmark = pytest.mark.integration


def meta() -> PayrollMetadata:
    return PayrollMetadata(uuid4(), uuid4())


def ctx(company: UUID, actor: UUID | None = None) -> SecurityContext:
    return replace(
        hr_context(company, actor_id=actor),
        permissions=frozenset(p.code for p in payroll_permission_registry().all()),
    )


@dataclass
class OperationsFixture:
    hr: HrFixture
    runtime: PayrollRuntime
    partner: BusinessPartner
    bank: BankAccount
    event: MessageEnvelope
    maker: UUID
    checker: UUID

    @property
    def company(self) -> UUID:
        return self.hr.employee.company_id


@asynccontextmanager
async def operations_fixture(*, ready: bool = False) -> AsyncIterator[OperationsFixture]:
    async with payroll_fixture() as hr:
        company = hr.employee.company_id
        employee = hr.employee.employee_id
        preparer = hr_context(company)
        app, marks = await prepare(hr, preparer)
        await app.ingest(preparer, company, marks, hr_metadata())
        allocation = PayrollAttendanceAllocation("ACT/2026", 0, 0, 0, 0, 0, D(0), 0, D(0), 1, 0)
        await app.assess_month(
            preparer,
            company,
            employee,
            COMPETENCE,
            policy(),
            hr_metadata(),
            payroll_allocation=allocation if ready else None,
        )
        await app.close_month(hr_context(company), company, employee, COMPETENCE, 1, hr_metadata())
        partner = BusinessPartner.create(
            company_id=company,
            tax_identity=TaxIdentity(TaxIdentityKind.CPF, "52998224725"),
            legal_name="Pessoa da Folha",
            roles=frozenset({PartnerRole.EMPLOYEE}),
            tax_regime=TaxRegime.NOT_APPLICABLE,
        )
        bank = BankAccount.create(
            partner=partner,
            coordinates=BankCoordinates("001", "00000000", "0001", "123456", "X", "09"),
            account_type=BankAccountType.CHECKING,
        ).add_pix_key(PixKey(PixKeyKind.CPF, "52998224725"))
        maker, checker = uuid4(), uuid4()
        async with hr.database.session() as session, session.begin():
            await BusinessPartnerRepository(session, company_id=company).add(
                partner, actor_id=maker
            )
            await BankAccountRepository(session, company_id=company).add(bank, actor_id=maker)
            row = await session.scalar(
                select(OutboxEventModel).where(
                    OutboxEventModel.event_type == "TimePeriodClosed",
                    OutboxEventModel.payload["company_id"].astext == str(company),
                )
            )
            assert row is not None
            event = MessageEnvelope.model_validate(row.payload)
        yield OperationsFixture(
            hr, compose_payroll(hr.database), partner, bank, event, maker, checker
        )


async def prepared_batch(data: OperationsFixture) -> dict:  # type: ignore[type-arg]
    app, company = data.runtime, data.company
    maker, checker = ctx(company, data.maker), ctx(company, data.checker)
    await app.enrollments.prepare(
        maker,
        company,
        data.hr.employee.employee_id,
        salary=D("3000"),
        monthly_hours=D("220"),
        dependants=0,
        apprentice=False,
        cpf="52998224725",
        partner_id=data.partner.id,
        account_id=data.bank.id,
        pix_key="52998224725",
        policy=PayrollPolicy("ACT/2026"),
        expected=None,
        key=uuid4().hex,
        metadata=meta(),
    )
    with pytest.raises(PayrollSodError):
        await app.enrollments.approve(
            maker, company, data.hr.employee.employee_id, 1, uuid4().hex, meta()
        )
    await app.enrollments.approve(
        checker, company, data.hr.employee.employee_id, 1, uuid4().hex, meta()
    )
    assert await app.periods.consume(data.event)
    assert not await app.periods.consume(data.event)
    if data.event.payload["payroll_summary"]["readiness"] != "READY":
        allocation = PayrollAttendanceAllocation("ACT/2026", 0, 0, 0, 0, 0, D(0), 0, D(0), 1, 0)
        await app.periods.classify(
            maker,
            company,
            data.event.message_id,
            allocation,
            "Conferência autorizada da competência",
            0,
            uuid4().hex,
            meta(),
        )
        with pytest.raises(PayrollSodError):
            await app.periods.approve(maker, company, data.event.message_id, 1, uuid4().hex, meta())
        await app.periods.approve(checker, company, data.event.message_id, 1, uuid4().hex, meta())
    taxes = await app.configuration.table(
        maker, company, brazil_2026(), None, None, uuid4().hex, meta()
    )
    rubrics = RubricCatalog(
        company, 1, date(2026, 1, 1), date(2026, 12, 31), "ACT/2026", standard_rubrics()
    )
    catalog = await app.configuration.catalog(
        maker, company, rubrics, None, None, uuid4().hex, meta()
    )
    batch = await app.batches.create(maker, company, COMPETENCE, uuid4().hex, meta())
    calculated = await app.batches.calculate(
        maker,
        company,
        UUID(batch["id"]),
        1,
        (
            PeriodCalculation(
                data.event.message_id,
                D(1),
                "DP: histórico da competência conferido sem outros vínculos",
                D(0),
                D(0),
                D(0),
                D(0),
                D(0),
            ),
        ),
        UUID(taxes["id"]),
        1,
        UUID(catalog["id"]),
        1,
        date(2026, 11, 5),
        uuid4().hex,
        meta(),
    )
    assert calculated["net_total"] == "92.50"
    assert calculated["stubs"][0]["gross"] == "100.00"
    return await app.batches.submit(
        maker, company, UUID(batch["id"]), calculated["version"], uuid4().hex, meta()
    )


@pytest.mark.parametrize("ready", [True, False])
def test_real_period_to_payroll_to_idempotent_m12_receipt(ready: bool) -> None:
    async def scenario() -> None:
        async with operations_fixture(ready=ready) as data:
            pending = await prepared_batch(data)
            app, company, id = data.runtime, data.company, UUID(pending["id"])
            with pytest.raises(PayrollSodError):
                await app.batches.close(
                    ctx(company, data.maker), company, id, pending["version"], uuid4().hex, meta()
                )
            key = uuid4().hex
            closed = await app.batches.close(
                ctx(company, data.checker), company, id, pending["version"], key, meta()
            )
            assert closed["status"] == "CLOSED"
            assert closed == await app.batches.close(
                ctx(company, data.checker), company, id, pending["version"], key, meta()
            )
            async with data.hr.database.session() as session:
                event = await session.scalar(
                    select(OutboxEventModel).where(
                        OutboxEventModel.event_type == "PayrollPayableRequested",
                        OutboxEventModel.payload["company_id"].astext == str(company),
                    )
                )
                assert event is not None
                envelope = MessageEnvelope.model_validate(event.payload)
                assert envelope.payload["amount"] == "92.50"
                assert str(data.maker) in envelope.payload["prepared_by"]
            consumer = PayrollTreasuryConsumer(data.hr.database)
            results = await asyncio.gather(*(consumer.consume(envelope) for _ in range(4)))
            assert sum(result.processed for result in results) == 1
            receipts = await app.queries.receipts(ctx(company), company, id)
            assert len(receipts) == 1
            assert receipts[0]["status"] == "PENDING_APPROVAL"
            assert not await app.queries.list(
                ctx(data.hr.other_company), data.hr.other_company, "stubs"
            )

    asyncio.run(scenario())


def test_changed_enrollment_requires_recalculation_and_zero_net_never_requests_payment() -> None:
    async def scenario() -> None:
        async with operations_fixture(ready=True) as data:
            pending = await prepared_batch(data)
            app, company, id = data.runtime, data.company, UUID(pending["id"])
            maker, checker = ctx(company, data.maker), ctx(company, data.checker)
            await app.enrollments.prepare(
                maker,
                company,
                data.hr.employee.employee_id,
                salary=D(0),
                monthly_hours=D(220),
                dependants=0,
                apprentice=False,
                cpf="52998224725",
                partner_id=data.partner.id,
                account_id=data.bank.id,
                pix_key=None,
                policy=PayrollPolicy("ACT/2026"),
                expected=2,
                key=uuid4().hex,
                metadata=meta(),
            )
            await app.enrollments.approve(
                checker, company, data.hr.employee.employee_id, 3, uuid4().hex, meta()
            )
            with pytest.raises(PayrollVersionConflictError):
                await app.batches.close(
                    checker, company, id, pending["version"], uuid4().hex, meta()
                )
            draft = await app.batches.review(
                maker,
                company,
                id,
                pending["version"],
                "Salário corrigido e conferido",
                uuid4().hex,
                meta(),
            )
            rules = (await app.queries.list(maker, company, "tables"))[0]
            catalog = (await app.queries.list(maker, company, "rubrics"))[0]
            calculated = await app.batches.calculate(
                maker,
                company,
                id,
                draft["version"],
                (
                    PeriodCalculation(
                        data.event.message_id,
                        D(1),
                        "Histórico DP conferido",
                        D(0),
                        D(0),
                        D(0),
                        D(0),
                        D(0),
                    ),
                ),
                UUID(rules["id"]),
                1,
                UUID(catalog["id"]),
                1,
                date(2026, 11, 5),
                uuid4().hex,
                meta(),
            )
            assert calculated["net_total"] == "0.00"
            submitted = await app.batches.submit(
                maker, company, id, calculated["version"], uuid4().hex, meta()
            )
            closed = await app.batches.close(
                checker, company, id, submitted["version"], uuid4().hex, meta()
            )
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(PaymentHandoffModel)
                        .where(PaymentHandoffModel.company_id == company)
                    )
                    == 0
                )
            replay = await app.batches.close(
                checker, company, id, closed["version"], uuid4().hex, meta()
            )
            assert replay["replayed"]

    asyncio.run(scenario())


def test_two_independent_closers_race_and_only_one_transition_commits() -> None:
    async def scenario() -> None:
        async with operations_fixture() as data:
            pending = await prepared_batch(data)

            async def close(actor: UUID) -> object:
                try:
                    return await data.runtime.batches.close(
                        ctx(data.company, actor),
                        data.company,
                        UUID(pending["id"]),
                        pending["version"],
                        uuid4().hex,
                        meta(),
                    )
                except PayrollVersionConflictError as error:
                    return error

            results = await asyncio.gather(close(data.checker), close(uuid4()))
            assert sum(isinstance(result, dict) for result in results) == 1
            assert sum(isinstance(result, PayrollVersionConflictError) for result in results) == 1
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(PaymentHandoffModel)
                        .where(PaymentHandoffModel.company_id == data.company)
                    )
                    == 1
                )

    asyncio.run(scenario())


def test_close_rolls_back_every_effect_then_retries_same_key_successfully() -> None:
    async def scenario() -> None:
        async with operations_fixture() as data:
            pending = await prepared_batch(data)
            app, company, id = data.runtime, data.company, UUID(pending["id"])
            failing = PayrollBatchService(
                PayrollCommands(
                    PostgresPayrollUnitOfWork(
                        data.hr.database, PayrollDirectoryAdapter, outbox=FailingOutbox()
                    ),
                    app.commands.authorization,
                )
            )
            key = uuid4().hex
            with pytest.raises(RuntimeError, match="outbox failure"):
                await failing.close(
                    ctx(company, data.checker), company, id, pending["version"], key, meta()
                )
            assert (await app.queries.get(ctx(company), company, "batches", id))[
                "status"
            ] == "PENDING_APPROVAL"
            async with data.hr.database.session() as session:
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(PaymentHandoffModel)
                        .where(PaymentHandoffModel.company_id == company)
                    )
                    == 0
                )
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(AuditEventModel)
                        .where(
                            AuditEventModel.company_id == company,
                            AuditEventModel.operation == "PayrollPayableRequested",
                        )
                    )
                    == 0
                )
            closed = await app.batches.close(
                ctx(company, data.checker), company, id, pending["version"], key, meta()
            )
            assert closed["status"] == "CLOSED"
            async with data.hr.database.session() as session, session.begin_nested() as savepoint:
                with pytest.raises(IntegrityError):
                    await session.execute(
                        update(PaymentHandoffModel)
                        .where(PaymentHandoffModel.company_id == company)
                        .values(request_id=uuid4())
                    )
                await savepoint.rollback()

    asyncio.run(scenario())


def test_changed_bank_blocks_close_and_review_preserves_immutable_stubs() -> None:
    async def scenario() -> None:
        async with operations_fixture() as data:
            pending = await prepared_batch(data)
            app, company, id = data.runtime, data.company, UUID(pending["id"])
            async with data.hr.database.session() as session, session.begin():
                await BankAccountRepository(session, company_id=company).save(
                    data.bank.deactivate(), expected_version=data.bank.version, actor_id=data.maker
                )
            with pytest.raises(PayrollConflictError):
                await app.batches.close(
                    ctx(company, data.checker), company, id, pending["version"], uuid4().hex, meta()
                )
            draft = await app.batches.review(
                ctx(company, data.maker),
                company,
                id,
                pending["version"],
                "Corrigir vínculo bancário",
                uuid4().hex,
                meta(),
            )
            assert draft["status"] == "DRAFT"
            assert draft["stub_ids"] == pending["stub_ids"]
            assert (
                await app.queries.get(ctx(company), company, "stubs", UUID(draft["stub_ids"][0]))
            )["net"] == "92.50"
            with pytest.raises(PayrollStateError):
                await app.batches.review(
                    ctx(company, data.maker),
                    company,
                    id,
                    draft["version"],
                    "x",
                    uuid4().hex,
                    meta(),
                )

    asyncio.run(scenario())
