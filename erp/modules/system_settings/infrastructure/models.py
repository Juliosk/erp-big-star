"""Tenant-bound current configuration, immutable revisions and encrypted secret material."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from erp.platform.database import Base


class CompanySettingsModel(Base):
    __tablename__ = "company_settings"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(
            "setting_group IN ('general','sales-billing','purchasing-finance','hr-payroll','integrations','connectivity')",
            name="setting_group",
        ),
        CheckConstraint("jsonb_typeof(values) = 'object'", name="values_object"),
        Index("ix_settings_company_updated", "company_id", "updated_at"),
        {"schema": "configuration"},
    )
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    setting_group: Mapped[str] = mapped_column(String(32), primary_key=True)
    values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    updated_by: Mapped[UUID] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SettingsRevisionModel(Base):
    __tablename__ = "settings_revision"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "setting_group"],
            [
                "configuration.company_settings.company_id",
                "configuration.company_settings.setting_group",
            ],
            name="fk_settings_revision_root",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("company_id", "id", name="uq_settings_revision_id"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("length(btrim(reason)) BETWEEN 8 AND 500", name="reason"),
        CheckConstraint(
            "jsonb_typeof(snapshot) = 'object' AND jsonb_typeof(changed_keys) = 'array'",
            name="snapshot_shape",
        ),
        Index("ix_settings_revision_history", "company_id", "setting_group", "created_at"),
        {"schema": "configuration"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    setting_group: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    id: Mapped[UUID] = mapped_column()
    actor_id: Mapped[UUID] = mapped_column()
    reason: Mapped[str] = mapped_column(String(500))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    changed_keys: Mapped[list[str]] = mapped_column(JSONB)
    request_id: Mapped[UUID] = mapped_column()
    correlation_id: Mapped[UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SettingsSecretModel(Base):
    __tablename__ = "settings_secret"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "setting_group"],
            [
                "configuration.company_settings.company_id",
                "configuration.company_settings.setting_group",
            ],
            name="fk_settings_secret_root",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(
            "octet_length(nonce) = 12 AND octet_length(ciphertext) > 16", name="cipher_shape"
        ),
        CheckConstraint(
            "(setting_group = 'integrations' AND secret_key IN ('access_token','refresh_token','client_secret')) OR (setting_group = 'connectivity' AND secret_key = 'password')",
            name="secret_catalog",
        ),
        {"schema": "configuration"},
    )
    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    setting_group: Mapped[str] = mapped_column(String(32), primary_key=True)
    secret_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    key_id: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
