"""Real PostgreSQL payroll snapshots, CRUD, concurrency, rollback and immutable closure."""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal as D
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.exc import IntegrityError

from erp.modules.payroll.application.persistence import (
    PayrollBatchRepositoryPort,
    PayStubRepositoryPort,
    RubricCatalogRepositoryPort,
    TaxRuleRepositoryPort,
    VariableEventRepositoryPort,
)
from erp.modules.payroll.domain import (
    PayrollBatch,
    PayrollEngine,
    PayrollInput,
    brazil_2026,
)
from erp.modules.payroll.domain.errors import (
    ImmutablePayrollError,
    PayrollConflictError,
    PayrollScopeError,
    PayrollVersionConflictError,
)
from erp.modules.payroll.infrastructure import (
    PayrollBatchRepository,
    PayStubRepository,
    RubricCatalogRepository,
    TaxRuleRepository,
    VariableEventRepository,
)
from erp.modules.payroll.infrastructure.models import (
    BatchStubModel,
    PayrollBatchModel,
    PayStubModel,
    RubricCatalogModel,
    RubricModel,
    StubVariableModel,
    TaxRuleSetModel,
)
from erp.platform.config import get_settings
from tests.integration.test_hr_repository import HrFixture, hr_fixture
from tests.unit.modules.payroll.samples import ADJUSTER, CHECKER, MAKER, PERIOD, event, source

pytestmark = pytest.mark.integration


@asynccontextmanager
async def payroll_fixture() -> AsyncIterator[HrFixture]:
    if re.fullmatch(r"erp_payroll_23[12]_[a-f0-9]{32}", get_settings().postgres_db) is None:
        pytest.skip("Use scripts/check_payroll_persistence.py for a disposable payroll database.")
    async with hr_fixture() as data:
        yield data


def payroll_source(data: HrFixture, *, company_id: UUID | None = None) -> PayrollInput:
    original = source()
    company = company_id or data.employee.company_id
    return replace(
        original,
        employee=replace(
            original.employee, company_id=company, employee_id=data.employee.employee_id
        ),
        attendance=replace(
            original.attendance, company_id=company, employee_id=data.employee.employee_id
        ),
        catalog=replace(original.catalog, company_id=company),
    )


async def definitions(
    data: HrFixture, *, variables: bool = False
) -> tuple[PayrollInput, UUID, UUID]:
    original = payroll_source(data)
    if variables:
        original = replace(
            original,
            variables=(
                event(
                    company_id=original.employee.company_id,
                    employee_id=original.employee.employee_id,
                ),
            ),
        )
    rules_id, catalog_id = uuid4(), uuid4()
    async with data.database.session() as session, session.begin():
        taxes: TaxRuleRepositoryPort = TaxRuleRepository(
            session, company_id=original.employee.company_id
        )
        catalog: RubricCatalogRepositoryPort = RubricCatalogRepository(
            session, company_id=original.employee.company_id
        )
        await taxes.add(rules_id, brazil_2026(), actor_id=MAKER)
        await catalog.add(catalog_id, original.catalog, actor_id=MAKER)
        if variables:
            events: VariableEventRepositoryPort = VariableEventRepository(
                session, company_id=original.employee.company_id
            )
            await events.add(original.variables[0], catalog_id=catalog_id, catalog_version=1)
    return original, rules_id, catalog_id


def test_definition_revisions_and_payslip_full_round_trip_survive_later_catalog_changes() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, tax_id, catalog_id = await definitions(data, variables=True)
            company = original.employee.company_id
            stub = PayrollEngine().calculate(original, brazil_2026())
            async with data.database.session() as session, session.begin():
                slips: PayStubRepositoryPort = PayStubRepository(session, company_id=company)
                assert (
                    await slips.add(
                        stub,
                        rules_id=tax_id,
                        rules_version=1,
                        catalog_id=catalog_id,
                        catalog_version=1,
                    )
                    == stub
                )
                assert await slips.get(stub.source.id) == stub
                catalog = RubricCatalogRepository(session, company_id=company)
                newer = replace(original.catalog, version=2, reference="CCT revision 2")
                assert (
                    await catalog.save(catalog_id, newer, expected_version=1, actor_id=ADJUSTER)
                ).version == 2
                taxes = TaxRuleRepository(session, company_id=company)
                assert (
                    await taxes.save(tax_id, brazil_2026(), expected_version=1, actor_id=ADJUSTER)
                ).version == 2
            async with data.database.session() as session:
                slips = PayStubRepository(session, company_id=company)
                restored = await slips.get(stub.source.id)
                assert restored == stub
                assert restored.fingerprint == stub.fingerprint
                assert await slips.list(
                    employee_id=original.employee.employee_id, competence=PERIOD
                ) == (stub,)
                assert await slips.get(uuid4()) is None
                assert (
                    await RubricCatalogRepository(session, company_id=company).get(
                        catalog_id, version=1
                    )
                ).value == original.catalog  # type: ignore[union-attr]
                assert await TaxRuleRepository(session, company_id=company).get(uuid4()) is None
                assert (
                    await TaxRuleRepository(session, company_id=company).get(tax_id, version=999)
                    is None
                )

    asyncio.run(scenario())


def test_batch_lifecycle_and_database_guards_freeze_closed_slips_and_membership() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data)
            company = original.employee.company_id
            stub = PayrollEngine().calculate(original, brazil_2026())
            draft = PayrollBatch(uuid4(), company, PERIOD, MAKER)
            async with data.database.session() as session, session.begin():
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                batches: PayrollBatchRepositoryPort = PayrollBatchRepository(
                    session, company_id=company
                )
                await batches.add(draft)
                populated = draft.with_stub(stub, ADJUSTER)
                await batches.save(populated, expected_version=1)
                pending = populated.submit()
                await batches.save(pending, expected_version=2)
                closed = pending.close(CHECKER)
                await batches.save(closed, expected_version=3)
                assert await batches.get(draft.id) == closed
                assert await batches.list(competence=PERIOD) == (closed,)
                assert await batches.list(limit=1, offset=1) == ()
                with pytest.raises(ImmutablePayrollError):
                    await batches.save(replace(closed, version=5), expected_version=4)
                with pytest.raises(ImmutablePayrollError):
                    await batches.delete(closed.id, expected_version=4)
                attacks: list[Any] = [
                    update(PayStubModel)
                    .where(PayStubModel.company_id == company)
                    .values(fingerprint="f" * 64),
                    delete(PayStubModel).where(PayStubModel.company_id == company),
                    update(PayrollBatchModel)
                    .where(PayrollBatchModel.company_id == company)
                    .values(version=99),
                    delete(PayrollBatchModel).where(PayrollBatchModel.company_id == company),
                    delete(BatchStubModel).where(BatchStubModel.company_id == company),
                    update(BatchStubModel)
                    .where(BatchStubModel.company_id == company)
                    .values(position=3),
                    update(TaxRuleSetModel)
                    .where(TaxRuleSetModel.company_id == company)
                    .values(payload_hash="f" * 64),
                    delete(RubricCatalogModel).where(RubricCatalogModel.company_id == company),
                    delete(RubricModel).where(RubricModel.company_id == company),
                    text("TRUNCATE payroll.pay_stub CASCADE"),
                ]
                for attack in attacks:
                    async with session.begin_nested() as savepoint:
                        with pytest.raises(IntegrityError):
                            await session.execute(attack)
                        await savepoint.rollback()

    asyncio.run(scenario())


def test_variable_crud_consumed_event_freezing_and_draft_batch_delete() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data, variables=True)
            company = original.employee.company_id
            variable = original.variables[0]
            async with data.database.session() as session, session.begin():
                events = VariableEventRepository(session, company_id=company)
                assert (await events.get(variable.id)).value == variable  # type: ignore[union-attr]
                revised = replace(variable, value=D("150"))
                assert (await events.save(revised, expected_version=1)).version == 2
                with pytest.raises(PayrollVersionConflictError):
                    await events.save(revised, expected_version=1)
                assert (
                    await events.list(
                        employee_id=variable.employee_id, competence=variable.competence
                    )
                )[0].version == 2
                unconsumed = replace(variable, id=uuid4())
                await events.add(unconsumed, catalog_id=catalog_id, catalog_version=1)
                await events.delete(unconsumed.id, expected_version=1)
                assert await events.get(unconsumed.id) is None
                stub = PayrollEngine().calculate(
                    replace(original, variables=(revised,)), brazil_2026()
                )
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                for operation in ("save", "delete"):
                    async with session.begin_nested() as savepoint:
                        if operation == "save":
                            with pytest.raises(PayrollConflictError):
                                await events.save(variable, expected_version=2)
                        else:
                            with pytest.raises(PayrollConflictError):
                                await events.delete(variable.id, expected_version=2)
                        await savepoint.rollback()
                draft = PayrollBatch(uuid4(), company, PERIOD, MAKER)
                batches = PayrollBatchRepository(session, company_id=company)
                await batches.add(draft)
                draft = draft.with_stub(stub, MAKER)
                await batches.save(draft, expected_version=1)
                await batches.delete(draft.id, expected_version=2)
                assert await batches.get(draft.id) is None
                assert (
                    await PayStubRepository(session, company_id=company).get(stub.source.id)
                ) == stub
                async with session.begin_nested() as savepoint:
                    with pytest.raises(IntegrityError):
                        await session.execute(
                            delete(StubVariableModel).where(StubVariableModel.company_id == company)
                        )
                    await savepoint.rollback()

    asyncio.run(scenario())


def test_cross_tenant_reads_writes_and_duplicate_definitions() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data)
            company = original.employee.company_id
            async with data.database.session() as session, session.begin():
                foreign = RubricCatalogRepository(session, company_id=data.other_company)
                assert await foreign.get(catalog_id) is None
                with pytest.raises(PayrollScopeError):
                    await foreign.add(uuid4(), original.catalog, actor_id=MAKER)
                same_id_other = replace(original.catalog, company_id=data.other_company)
                await foreign.add(catalog_id, same_id_other, actor_id=MAKER)
                assert (await foreign.get(catalog_id)).value == same_id_other  # type: ignore[union-attr]
                assert (
                    await RubricCatalogRepository(session, company_id=company).get(catalog_id)
                ).value == original.catalog  # type: ignore[union-attr]
                with pytest.raises(PayrollVersionConflictError):
                    await foreign.save(
                        uuid4(),
                        replace(same_id_other, version=2),
                        expected_version=1,
                        actor_id=MAKER,
                    )
                async with session.begin_nested() as savepoint:
                    with pytest.raises(PayrollConflictError):
                        await TaxRuleRepository(session, company_id=company).add(
                            rules_id, brazil_2026(), actor_id=MAKER
                        )
                    await savepoint.rollback()
                stub = PayrollEngine().calculate(original, brazil_2026())
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                assert (
                    await PayStubRepository(session, company_id=data.other_company).get(
                        stub.source.id
                    )
                    is None
                )
                with pytest.raises(PayrollScopeError):
                    await PayStubRepository(session, company_id=data.other_company).add(
                        stub,
                        rules_id=rules_id,
                        rules_version=1,
                        catalog_id=catalog_id,
                        catalog_version=1,
                    )
                batch = PayrollBatch(uuid4(), company, PERIOD, MAKER)
                await PayrollBatchRepository(session, company_id=company).add(batch)
                assert (
                    await PayrollBatchRepository(session, company_id=data.other_company).get(
                        batch.id
                    )
                    is None
                )
                with pytest.raises(PayrollVersionConflictError):
                    await PayrollBatchRepository(session, company_id=data.other_company).delete(
                        batch.id, expected_version=1
                    )

    asyncio.run(scenario())


def test_caller_rollback_undoes_definitions_variables_slips_and_batch_atomically() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original = payroll_source(data)
            company, rules_id, catalog_id, batch_id = (
                original.employee.company_id,
                uuid4(),
                uuid4(),
                uuid4(),
            )
            async with data.database.session() as session, session.begin() as transaction:
                await TaxRuleRepository(session, company_id=company).add(
                    rules_id, brazil_2026(), actor_id=MAKER
                )
                await RubricCatalogRepository(session, company_id=company).add(
                    catalog_id, original.catalog, actor_id=MAKER
                )
                stub = PayrollEngine().calculate(original, brazil_2026())
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                await PayrollBatchRepository(session, company_id=company).add(
                    PayrollBatch(batch_id, company, PERIOD, MAKER)
                )
                async with data.database.session() as observer:
                    assert (
                        await PayStubRepository(observer, company_id=company).get(stub.source.id)
                        is None
                    )
                await transaction.rollback()
            async with data.database.session() as session:
                assert await TaxRuleRepository(session, company_id=company).get(rules_id) is None
                assert (
                    await RubricCatalogRepository(session, company_id=company).get(catalog_id)
                    is None
                )
                assert (
                    await PayStubRepository(session, company_id=company).get(stub.source.id) is None
                )
                assert (
                    await PayrollBatchRepository(session, company_id=company).get(batch_id) is None
                )

    asyncio.run(scenario())


def test_concurrent_batch_edits_have_exactly_one_winner() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            company = data.employee.company_id
            batch = PayrollBatch(uuid4(), company, PERIOD, MAKER)
            async with data.database.session() as session, session.begin():
                await PayrollBatchRepository(session, company_id=company).add(batch)
            barrier = asyncio.Barrier(2)

            async def edit(actor: UUID) -> PayrollBatch | PayrollVersionConflictError:
                try:
                    async with data.database.session() as session, session.begin():
                        await asyncio.wait_for(barrier.wait(), 10)
                        return await PayrollBatchRepository(session, company_id=company).save(
                            replace(batch, contributors=batch.contributors | {actor}, version=2),
                            expected_version=1,
                        )
                except PayrollVersionConflictError as error:
                    return error

            outcomes = await asyncio.wait_for(asyncio.gather(edit(uuid4()), edit(uuid4())), 20)
            assert sum(isinstance(value, PayrollBatch) for value in outcomes) == 1
            assert sum(isinstance(value, PayrollVersionConflictError) for value in outcomes) == 1

    asyncio.run(scenario())
