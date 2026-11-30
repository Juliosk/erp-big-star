"""Finished production quantities never mix intermediate goods or material units."""

from decimal import Decimal as D
from uuid import uuid4

from erp.apps.analytics_sources import production_yields
from erp.modules.analytics.domain.engines import ManufacturingKPIEngine
from erp.modules.analytics.domain.metrics import MetricCode
from erp.modules.analytics.domain.values import FactSet
from erp.modules.production.infrastructure.production_order_model import (
    ProductionOrderModel,
    ProductionOrderOperationExecutionModel,
)
from erp.modules.production.infrastructure.shop_floor_model import (
    ScrapRecordModel,
    ShopFloorOperationLogModel,
)
from tests.unit.modules.analytics.samples import OBSERVED, SCOPE


def test_final_operation_only_and_raw_material_scrap_is_an_explicit_coverage_gap() -> None:
    id_, product = uuid4(), uuid4()
    order = ProductionOrderModel(id=id_, product_id=product, planned_uom="PC")
    operations = tuple(
        ProductionOrderOperationExecutionModel(production_order_id=id_, sequence=n)
        for n in (10, 20)
    )
    logs = tuple(
        ShopFloorOperationLogModel(
            id=uuid4(),
            production_order_id=id_,
            operation_sequence=seq,
            good_quantity=q,
            occurred_at=OBSERVED.replace(month=10, day=10),
        )
        for seq, q in ((10, D(100)), (20, D(90)))
    )
    scrap = ScrapRecordModel(
        id=uuid4(),
        production_order_id=id_,
        product_id=product,
        quantity=D(10),
        occurred_at=logs[0].occurred_at,
    )
    facts = production_yields(SCOPE, (order,), operations, logs, (scrap,), complete=True)
    assert facts.complete
    assert sum(r.good for r in facts.facts) == 90
    assert sum(r.scrap for r in facts.facts) == 10
    result = ManufacturingKPIEngine().calculate(SCOPE, FactSet((), True), facts, uom="PC")
    assert result.get(MetricCode.SCRAP_RATE, (("uom", "PC"),)).value == D(10)
    raw = ScrapRecordModel(
        id=uuid4(),
        production_order_id=id_,
        product_id=uuid4(),
        quantity=D(500),
        occurred_at=logs[0].occurred_at,
    )
    incomplete = production_yields(SCOPE, (order,), operations, logs, (scrap, raw), complete=True)
    assert not incomplete.complete
    assert sum(r.scrap for r in incomplete.facts) == 10
    assert (
        ManufacturingKPIEngine()
        .calculate(SCOPE, FactSet((), True), incomplete, uom="PC")
        .get(MetricCode.SCRAP_RATE, (("uom", "PC"),))
        .value
        is None
    )
