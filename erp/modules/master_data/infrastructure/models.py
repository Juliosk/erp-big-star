"""MDM-owned relational mappings; root versions cover their contained collections."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from erp.platform.database import Base


class BusinessPartnerModel(Base):
    __tablename__ = "business_partner"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "identity_country_code",
            "identity_kind",
            "identity_value",
            name="uq_mdm_partner_identity",
        ),
        UniqueConstraint(
            "company_id",
            "id",
            "identity_kind",
            "identity_country_code",
            "identity_value",
            name="uq_mdm_partner_holder",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("status IN ('ACTIVE', 'INACTIVE', 'BLOCKED')", name="status"),
        CheckConstraint("identity_country_code ~ '^[A-Z]{2}$'", name="identity_country"),
        CheckConstraint(
            "(identity_kind = 'CPF' AND identity_country_code = 'BR' "
            "AND identity_value ~ '^[0-9]{11}$' AND tax_regime = 'NOT_APPLICABLE') OR "
            "(identity_kind = 'CNPJ' AND identity_country_code = 'BR' "
            "AND identity_value ~ '^[A-Z0-9]{12}[0-9]{2}$' "
            "AND tax_regime IN ('1','2','3','4')) OR "
            "(identity_kind = 'FOREIGN' AND identity_country_code <> 'BR' "
            "AND identity_value ~ '^[A-Z0-9][A-Z0-9 ._/-]{1,59}$' "
            "AND tax_regime = 'NOT_APPLICABLE')",
            name="identity_regime",
        ),
        CheckConstraint("length(btrim(legal_name)) > 0", name="legal_name"),
        Index("ix_mdm_partner_company_name", "company_id", "legal_name", "id"),
        Index("ix_mdm_partner_company_status", "company_id", "status"),
        {"schema": "master_data"},
    )

    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin.company.id", ondelete="RESTRICT"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    identity_kind: Mapped[str] = mapped_column(String(16))
    identity_country_code: Mapped[str] = mapped_column(String(2))
    identity_value: Mapped[str] = mapped_column(String(60))
    legal_name: Mapped[str] = mapped_column(String(250))
    trade_name: Mapped[str | None] = mapped_column(String(250))
    tax_regime: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[UUID] = mapped_column()
    updated_by: Mapped[UUID] = mapped_column()


class BusinessPartnerRoleModel(Base):
    __tablename__ = "business_partner_role"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "partner_id"],
            ["master_data.business_partner.company_id", "master_data.business_partner.id"],
            name="fk_mdm_role_partner",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "role IN ('CUSTOMER','SUPPLIER','CARRIER','REPRESENTATIVE','EMPLOYEE')", name="role"
        ),
        Index("ix_mdm_role_company_role", "company_id", "role", "partner_id"),
        {"schema": "master_data"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    partner_id: Mapped[UUID] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)


class PartnerAddressModel(Base):
    __tablename__ = "partner_address"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "partner_id"],
            ["master_data.business_partner.company_id", "master_data.business_partner.id"],
            name="fk_mdm_address_partner",
            ondelete="CASCADE",
        ),
        UniqueConstraint("company_id", "partner_id", "code", name="uq_mdm_address_code"),
        UniqueConstraint("company_id", "partner_id", "position", name="uq_mdm_address_position"),
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint("address_use IN ('REGISTERED','BILLING','SHIPPING')", name="address_use"),
        CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country"),
        CheckConstraint("code = upper(btrim(code)) AND length(code) > 0", name="code"),
        CheckConstraint(
            "country_code <> 'BR' OR (postal_code ~ '^[0-9]{8}$' AND "
            "region IN ('AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS',"
            "'MG','PA','PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO'))",
            name="brazilian_address",
        ),
        Index("ix_mdm_address_partner", "company_id", "partner_id"),
        Index(
            "uq_mdm_address_primary",
            "company_id",
            "partner_id",
            "address_use",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
        {"schema": "master_data"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    partner_id: Mapped[UUID] = mapped_column()
    code: Mapped[str] = mapped_column(String(50))
    position: Mapped[int] = mapped_column(Integer)
    address_use: Mapped[str] = mapped_column(String(16))
    street: Mapped[str] = mapped_column(String(200))
    number: Mapped[str] = mapped_column(String(200))
    district: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(200))
    region: Mapped[str] = mapped_column(String(200))
    postal_code: Mapped[str] = mapped_column(String(20))
    country_code: Mapped[str] = mapped_column(String(2))
    complement: Mapped[str] = mapped_column(String(200))
    is_primary: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class BankAccountModel(Base):
    __tablename__ = "bank_account"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "partner_id", "holder_kind", "holder_country_code", "holder_value"],
            [
                "master_data.business_partner.company_id",
                "master_data.business_partner.id",
                "master_data.business_partner.identity_kind",
                "master_data.business_partner.identity_country_code",
                "master_data.business_partner.identity_value",
            ],
            name="fk_mdm_bank_partner_holder",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="status"),
        CheckConstraint("account_type IN ('CHECKING','SAVINGS','PAYMENT')", name="account_type"),
        CheckConstraint(
            "holder_country_code = 'BR' AND holder_kind IN ('CPF','CNPJ')", name="holder"
        ),
        CheckConstraint("bank_code IS NOT NULL OR ispb IS NOT NULL", name="bank_identity"),
        CheckConstraint("bank_code IS NULL OR bank_code ~ '^[0-9]{3}$'", name="compe"),
        CheckConstraint("ispb IS NULL OR ispb ~ '^[A-Z0-9]{8}$'", name="ispb"),
        CheckConstraint("branch_number ~ '^[0-9]{1,5}$'", name="branch"),
        CheckConstraint("account_number ~ '^[0-9]{1,20}$'", name="account"),
        CheckConstraint("branch_digit ~ '^[A-Z0-9]?$'", name="branch_digit"),
        CheckConstraint("account_digit ~ '^[A-Z0-9]{0,2}$'", name="account_digit"),
        Index("ix_mdm_bank_partner", "company_id", "partner_id", "status", "id"),
        Index(
            "uq_mdm_bank_compe",
            "company_id",
            "bank_code",
            "branch_number",
            "account_number",
            "account_type",
            unique=True,
            postgresql_where=text("bank_code IS NOT NULL"),
        ),
        Index(
            "uq_mdm_bank_ispb",
            "company_id",
            "ispb",
            "branch_number",
            "account_number",
            "account_type",
            unique=True,
            postgresql_where=text("ispb IS NOT NULL"),
        ),
        {"schema": "master_data"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    partner_id: Mapped[UUID] = mapped_column()
    holder_kind: Mapped[str] = mapped_column(String(16))
    holder_country_code: Mapped[str] = mapped_column(String(2))
    holder_value: Mapped[str] = mapped_column(String(60))
    bank_code: Mapped[str | None] = mapped_column(String(3))
    ispb: Mapped[str | None] = mapped_column(String(8))
    branch_number: Mapped[str] = mapped_column(String(5))
    account_number: Mapped[str] = mapped_column(String(20))
    branch_digit: Mapped[str] = mapped_column(String(1))
    account_digit: Mapped[str] = mapped_column(String(2))
    account_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[UUID] = mapped_column()
    updated_by: Mapped[UUID] = mapped_column()


class PixKeyModel(Base):
    __tablename__ = "pix_key"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["master_data.bank_account.company_id", "master_data.bank_account.id"],
            name="fk_mdm_pix_bank",
            ondelete="CASCADE",
        ),
        UniqueConstraint("company_id", "value", name="uq_mdm_pix_company_value"),
        UniqueConstraint("company_id", "bank_account_id", "position", name="uq_mdm_pix_position"),
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint("kind IN ('CPF','CNPJ','PHONE','EMAIL','EVP')", name="kind"),
        CheckConstraint("length(value) > 0", name="value"),
        {"schema": "master_data"},
    )

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    bank_account_id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    value: Mapped[str] = mapped_column(String(77), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)


__all__ = [
    "BankAccountModel",
    "BusinessPartnerModel",
    "BusinessPartnerRoleModel",
    "PartnerAddressModel",
    "PixKeyModel",
]
