"""M12-owned receipt of governed payroll payment requests; never implies settlement."""

import hashlib
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from erp.modules.finance.payroll_contracts import (
    InvalidPayrollPaymentRequest,
    PayrollPaymentRequestData,
)
from erp.platform.database import Base, Database
from erp.platform.inbox import InboxProcessResult, InboxService
from erp.platform.messaging import MessageEnvelope, MessageKind


class PayrollPaymentRequestModel(Base):
    __tablename__ = "payroll_payment_request"
    __table_args__ = (
        ForeignKeyConstraint(["company_id"], ["admin.company.id"], ondelete="RESTRICT"),
        UniqueConstraint("company_id", "source_event_id", name="uq_finance_payroll_event"),
        UniqueConstraint("company_id", "batch_id", "stub_id", name="uq_finance_payroll_source"),
        CheckConstraint("status = 'PENDING_APPROVAL'", name="status"),
        CheckConstraint("version = 1", name="version"),
        {"schema": "finance"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    request_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_event_id: Mapped[UUID] = mapped_column()
    batch_id: Mapped[UUID] = mapped_column()
    stub_id: Mapped[UUID] = mapped_column()
    status: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer)
    payload_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PayrollTreasuryConsumer:
    def __init__(self, database: Database, inbox: InboxService | None = None) -> None:
        self.database, self.inbox = database, inbox or InboxService()

    async def consume(self, event: MessageEnvelope) -> InboxProcessResult:
        data = PayrollPaymentRequestData.from_payload(event.payload)
        if (
            event.message_kind is not MessageKind.DOMAIN_EVENT
            or event.message_type != "PayrollPayableRequested"
            or event.event_version != 1
            or event.producer_module != "payroll"
            or event.producer_domain != "payroll"
            or event.aggregate_type != "payroll"
            or event.company_id != data.company_id
            or event.aggregate_id != data.request_id
            or event.aggregate_version is None
        ):
            raise InvalidPayrollPaymentRequest("Invalid payroll handoff envelope.")
        fingerprint = hashlib.sha256(
            json.dumps(data.payload(), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

        async def effect(session: AsyncSession, message: MessageEnvelope) -> None:
            await session.execute(
                insert(PayrollPaymentRequestModel)
                .values(
                    company_id=data.company_id,
                    request_id=data.request_id,
                    source_event_id=message.message_id,
                    batch_id=data.batch_id,
                    stub_id=data.stub_id,
                    status="PENDING_APPROVAL",
                    version=1,
                    payload_hash=fingerprint,
                    payload=data.payload(),
                )
                .on_conflict_do_nothing()
            )
            rows = (
                await session.scalars(
                    select(PayrollPaymentRequestModel).where(
                        PayrollPaymentRequestModel.company_id == data.company_id,
                        or_(
                            PayrollPaymentRequestModel.request_id == data.request_id,
                            PayrollPaymentRequestModel.source_event_id == message.message_id,
                            (PayrollPaymentRequestModel.batch_id == data.batch_id)
                            & (PayrollPaymentRequestModel.stub_id == data.stub_id),
                        ),
                    )
                )
            ).all()
            if len(rows) != 1 or rows[0].payload_hash != fingerprint:
                raise InvalidPayrollPaymentRequest("Conflicting payroll payment request replay.")

        async with self.database.session() as session, session.begin():
            # Verify conflicts even for a transport-level duplicate, before Inbox short-circuits.
            existing = await session.scalar(
                select(PayrollPaymentRequestModel).where(
                    PayrollPaymentRequestModel.company_id == data.company_id,
                    PayrollPaymentRequestModel.source_event_id == event.message_id,
                )
            )
            if existing is not None and existing.payload_hash != fingerprint:
                raise InvalidPayrollPaymentRequest("Conflicting payroll event identity.")
            return await self.inbox.process(
                session,
                consumer_name="finance.payroll-payment-requests.v1",
                envelope=event,
                effect=effect,
            )


class PayrollTreasuryReceiptDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def receipts(self, company_id: UUID, batch_id: UUID) -> tuple[dict[str, Any], ...]:
        rows = await self.session.scalars(
            select(PayrollPaymentRequestModel)
            .where(
                PayrollPaymentRequestModel.company_id == company_id,
                PayrollPaymentRequestModel.batch_id == batch_id,
            )
            .order_by(PayrollPaymentRequestModel.request_id)
        )
        return tuple(
            {
                "id": str(row.request_id),
                "batch_id": str(row.batch_id),
                "stub_id": str(row.stub_id),
                "status": row.status,
            }
            for row in rows
        )


__all__ = [
    "PayrollPaymentRequestModel",
    "PayrollTreasuryConsumer",
    "PayrollTreasuryReceiptDirectory",
]
