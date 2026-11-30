"""Complete synthetic normalized evidence; no operational DB or personal information."""

from uuid import uuid4

from erp.modules.analytics.application.read_models import AnalyticalEvidence
from erp.modules.analytics.domain.values import FactSet
from tests.unit.modules.analytics.samples import (
    SCOPE,
    attendance,
    bank,
    due,
    exposure,
    order,
    output,
    payroll,
    revenue,
)


def evidence() -> AnalyticalEvidence:
    return AnalyticalEvidence(
        uuid4(),
        SCOPE,
        FactSet((revenue(),), True),
        FactSet((order(),), True),
        FactSet((due(),), True),
        FactSet((output(),), True),
        FactSet((exposure(),), True),
        None,
        FactSet((bank(),), True),
        FactSet((payroll(),), True),
        FactSet((attendance(),), True),
    )
