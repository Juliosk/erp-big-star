"""Deterministic source event fixtures without PostgreSQL adapters."""

from uuid import UUID, uuid4

from erp.modules.hr.application.payroll_summary import payroll_summary
from erp.platform.messaging import MessageEnvelope, MessageKind
from tests.unit.modules.hr.test_payroll_summary import allocation, attendance
from tests.unit.modules.payroll.samples import CHECKER, MAKER, PERIOD


def message(company_id: UUID) -> MessageEnvelope:
    return MessageEnvelope.new(
        message_kind=MessageKind.DOMAIN_EVENT,
        message_type="TimePeriodClosed",
        event_version=1,
        producer_module="hr",
        producer_domain="hr",
        aggregate_type="attendance",
        aggregate_id=uuid4(),
        aggregate_version=2,
        company_id=company_id,
        branch_id=None,
        correlation_id=uuid4(),
        causation_id=None,
        request_id=uuid4(),
        payload={},
    )


def enriched(company_id: UUID) -> MessageEnvelope:
    envelope = message(company_id)
    return envelope.model_copy(
        update={
            "payload": {
                "period_id": str(envelope.aggregate_id),
                "company_id": str(company_id),
                "employee_id": str(uuid4()),
                "competence": PERIOD.isoformat(),
                "version": 2,
                "closed_by": str(CHECKER),
                "source_hash": "a" * 64,
                "bank_seconds": 0,
                "payroll_summary": payroll_summary(
                    attendance(), PERIOD, allocation=allocation(), authorized_by=MAKER
                ),
            }
        }
    )
