"""Repository guards against stale source evidence, invalid revisions and direct tenant leakage."""

import asyncio
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import insert, update
from sqlalchemy.exc import IntegrityError

from erp.modules.payroll.domain import (
    PayrollBatch,
    PayrollBatchStatus,
    PayrollEngine,
    PayrollError,
    brazil_2026,
)
from erp.modules.payroll.domain.errors import PayrollVersionConflictError
from erp.modules.payroll.infrastructure import (
    PayrollBatchRepository,
    PayStubRepository,
    RubricCatalogRepository,
    TaxRuleRepository,
    VariableEventRepository,
)
from erp.modules.payroll.infrastructure.models import BatchStubModel
from tests.integration.test_payroll_repository import definitions, payroll_fixture
from tests.unit.modules.payroll.samples import CHECKER, MAKER, PERIOD, event


def test_database_cannot_launder_calculators_or_variable_authors_out_of_closure_sod() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data, variables=True)
            company = original.employee.company_id
            calculator = uuid4()
            original = replace(original, prepared_by=calculator)
            stub = PayrollEngine().calculate(original, brazil_2026())
            async with data.database.session() as session, session.begin():
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                draft = PayrollBatch(uuid4(), company, PERIOD, MAKER)
                await PayrollBatchRepository(session, company_id=company).add(draft)
                await session.execute(
                    insert(BatchStubModel).values(
                        company_id=company,
                        batch_id=draft.id,
                        employee_id=stub.source.employee.employee_id,
                        competence=PERIOD,
                        stub_id=stub.source.id,
                        position=0,
                    )
                )
                from erp.modules.payroll.infrastructure.models import PayrollBatchModel

                for authors in ([str(MAKER)], [str(MAKER), str(calculator)]):
                    async with session.begin_nested() as savepoint:
                        with pytest.raises(IntegrityError):
                            await session.execute(
                                update(PayrollBatchModel)
                                .where(
                                    PayrollBatchModel.company_id == company,
                                    PayrollBatchModel.id == draft.id,
                                )
                                .values(status="PENDING_APPROVAL", version=2, contributors=authors)
                            )
                        await savepoint.rollback()
                batches = PayrollBatchRepository(session, company_id=company)
                populated = await batches.get(draft.id)
                assert populated is not None
                await batches.save(populated.submit(), expected_version=1)

    asyncio.run(scenario())


pytestmark = pytest.mark.integration


def test_invalid_definitions_missing_evidence_and_variable_reclassification_are_blocked() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data, variables=True)
            company = original.employee.company_id
            async with data.database.session() as session, session.begin():
                catalogs = RubricCatalogRepository(session, company_id=company)
                taxes = TaxRuleRepository(session, company_id=company)
                invalid: Any = None
                with pytest.raises(PayrollError):
                    await taxes.add(uuid4(), invalid, actor_id=MAKER)
                with pytest.raises(PayrollError):
                    await catalogs.add(
                        uuid4(), replace(original.catalog, version=2), actor_id=MAKER
                    )
                rules = brazil_2026()
                # Synthetic next-year fixture, not a statutory table for operational use.
                disjoint = replace(
                    rules,
                    irrf=replace(
                        rules.irrf,
                        valid_from=date(2027, 1, 1),
                        valid_until=date(2027, 12, 31),
                        source="SYNTHETIC cross-year persistence fixture",
                    ),
                )
                cross_year_id = uuid4()
                await taxes.add(cross_year_id, disjoint, actor_id=MAKER)
                assert (await taxes.get(cross_year_id)).value == disjoint  # type: ignore[union-attr]
                variables = VariableEventRepository(session, company_id=company)
                for code in ("SALARY", "OTHER_CHARGE"):
                    with pytest.raises(PayrollError):
                        await variables.add(
                            event(
                                code, company_id=company, employee_id=original.employee.employee_id
                            ),
                            catalog_id=catalog_id,
                            catalog_version=1,
                        )
                with pytest.raises(PayrollError):
                    await variables.add(
                        original.variables[0], catalog_id=uuid4(), catalog_version=1
                    )
                with pytest.raises(PayrollError):
                    await variables.save(
                        replace(original.variables[0], employee_id=uuid4()), expected_version=1
                    )
                with pytest.raises(PayrollVersionConflictError):
                    await variables.save(
                        replace(original.variables[0], id=uuid4()), expected_version=1
                    )
                with pytest.raises(PayrollVersionConflictError):
                    await variables.delete(uuid4(), expected_version=1)
                slips = PayStubRepository(session, company_id=company)
                stub = PayrollEngine().calculate(original, rules)
                for rule, catalog in ((uuid4(), catalog_id), (rules_id, uuid4())):
                    with pytest.raises(PayrollError):
                        await slips.add(
                            stub,
                            rules_id=rule,
                            rules_version=1,
                            catalog_id=catalog,
                            catalog_version=1,
                        )
                newer_rules = replace(rules, fgts_rate=D(".09"))
                mismatch = PayrollEngine().calculate(original, newer_rules)
                with pytest.raises(PayrollError):
                    await slips.add(
                        mismatch,
                        rules_id=rules_id,
                        rules_version=1,
                        catalog_id=catalog_id,
                        catalog_version=1,
                    )
                changed_catalog = replace(original.catalog, reference="Other approved catalog")
                mismatch = PayrollEngine().calculate(
                    replace(original, catalog=changed_catalog), rules
                )
                with pytest.raises(PayrollError):
                    await slips.add(
                        mismatch,
                        rules_id=rules_id,
                        rules_version=1,
                        catalog_id=catalog_id,
                        catalog_version=1,
                    )
                for variable in (
                    replace(original.variables[0], id=uuid4()),
                    replace(original.variables[0], value=D("150")),
                ):
                    missing = PayrollEngine().calculate(
                        replace(original, variables=(variable,)), rules
                    )
                    with pytest.raises(PayrollError):
                        await slips.add(
                            missing,
                            rules_id=rules_id,
                            rules_version=1,
                            catalog_id=catalog_id,
                            catalog_version=1,
                        )
                await slips.add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                assert await slips.list() == (stub,)
                assert await slips.list(limit=1, offset=1) == ()

    asyncio.run(scenario())


def test_batch_transition_guards_missing_slips_and_historical_authors() -> None:
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data)
            company = original.employee.company_id
            stub = PayrollEngine().calculate(original, brazil_2026())
            async with data.database.session() as session, session.begin():
                batches = PayrollBatchRepository(session, company_id=company)
                draft = PayrollBatch(uuid4(), company, PERIOD, MAKER)
                with pytest.raises(PayrollError):
                    await batches.add(replace(draft, version=2))
                with pytest.raises(PayrollError):
                    await batches.add(draft.with_stub(stub, MAKER).submit())
                await batches.add(draft)
                with pytest.raises(PayrollError):
                    await batches.save(draft, expected_version=1)
                with pytest.raises(PayrollVersionConflictError):
                    await batches.save(replace(draft, id=uuid4(), version=2), expected_version=1)
                for changes in ({"competence": date(2026, 10, 1)}, {"prepared_by": uuid4()}):
                    with pytest.raises(PayrollError):
                        await batches.save(replace(draft, version=2, **changes), expected_version=1)
                async with session.begin_nested() as savepoint:
                    with pytest.raises(PayrollError):
                        await batches.save(draft.with_stub(stub, MAKER), expected_version=1)
                    await savepoint.rollback()
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                populated = draft.with_stub(stub, MAKER)
                await batches.save(populated, expected_version=1)
                with pytest.raises(PayrollError):
                    await batches.save(
                        replace(
                            populated,
                            status=PayrollBatchStatus.CLOSED,
                            closed_by=CHECKER,
                            version=3,
                        ),
                        expected_version=2,
                    )
                extra_author = uuid4()
                adjusted = replace(
                    populated, contributors=populated.contributors | {extra_author}, version=3
                )
                await batches.save(adjusted, expected_version=2)
                with pytest.raises(PayrollError):
                    await batches.save(replace(populated, version=4), expected_version=3)
                pending = adjusted.submit()
                await batches.save(pending, expected_version=3)
                with pytest.raises(PayrollError):
                    await batches.save(replace(pending, version=5), expected_version=4)
                alternative = PayrollEngine().calculate(
                    replace(original, id=uuid4()), brazil_2026()
                )
                with pytest.raises(PayrollError):
                    await batches.save(
                        replace(pending.close(CHECKER), stubs=(alternative,)), expected_version=4
                    )
                assert await batches.list() == (pending,)

    asyncio.run(scenario())


def test_database_foreign_keys_and_sod_trigger_block_cross_tenant_membership_and_direct_self_closure() -> (
    None
):
    async def scenario() -> None:
        async with payroll_fixture() as data:
            original, rules_id, catalog_id = await definitions(data)
            company = original.employee.company_id
            stub = PayrollEngine().calculate(original, brazil_2026())
            async with data.database.session() as session, session.begin():
                await PayStubRepository(session, company_id=company).add(
                    stub,
                    rules_id=rules_id,
                    rules_version=1,
                    catalog_id=catalog_id,
                    catalog_version=1,
                )
                batches = PayrollBatchRepository(session, company_id=company)
                empty = PayrollBatch(uuid4(), company, PERIOD, MAKER)
                await batches.add(empty)
                own = PayrollBatch(uuid4(), company, PERIOD, MAKER)
                await batches.add(own)
                pending = own.with_stub(stub, MAKER).submit()
                await batches.save(pending, expected_version=1)
                foreign = PayrollBatch(uuid4(), data.other_company, PERIOD, MAKER)
                await PayrollBatchRepository(session, company_id=data.other_company).add(foreign)
                from erp.modules.payroll.infrastructure.models import PayrollBatchModel

                attacks = [
                    insert(BatchStubModel).values(
                        company_id=data.other_company,
                        batch_id=foreign.id,
                        employee_id=stub.source.employee.employee_id,
                        competence=PERIOD,
                        stub_id=stub.source.id,
                        position=0,
                    ),
                    update(PayrollBatchModel)
                    .where(
                        PayrollBatchModel.company_id == company, PayrollBatchModel.id == pending.id
                    )
                    .values(status="CLOSED", closed_by=MAKER, version=4),
                    update(PayrollBatchModel)
                    .where(
                        PayrollBatchModel.company_id == company, PayrollBatchModel.id == empty.id
                    )
                    .values(status="PENDING_APPROVAL", version=2),
                ]
                for attack in attacks:
                    async with session.begin_nested() as savepoint:
                        with pytest.raises(IntegrityError):
                            await session.execute(attack)
                        await savepoint.rollback()

    asyncio.run(scenario())
