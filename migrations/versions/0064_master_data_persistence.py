"""Persist company-bound MDM partners, roles, addresses, accounts and PIX keys."""

import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS master_data")
    op.create_table(
        "business_partner",
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity_kind", sa.String(length=16), nullable=False),
        sa.Column("identity_country_code", sa.String(length=2), nullable=False),
        sa.Column("identity_value", sa.String(length=60), nullable=False),
        sa.Column("legal_name", sa.String(length=250), nullable=False),
        sa.Column("trade_name", sa.String(length=250), nullable=True),
        sa.Column("tax_regime", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(identity_kind = 'CPF' AND identity_country_code = 'BR' AND identity_value ~ '^[0-9]{11}$' AND tax_regime = 'NOT_APPLICABLE') OR (identity_kind = 'CNPJ' AND identity_country_code = 'BR' AND identity_value ~ '^[A-Z0-9]{12}[0-9]{2}$' AND tax_regime IN ('1','2','3','4')) OR (identity_kind = 'FOREIGN' AND identity_country_code <> 'BR' AND identity_value ~ '^[A-Z0-9][A-Z0-9 ._/-]{1,59}$' AND tax_regime = 'NOT_APPLICABLE')",
            name=op.f("ck_business_partner_identity_regime"),
        ),
        sa.CheckConstraint(
            "identity_country_code ~ '^[A-Z]{2}$'",
            name=op.f("ck_business_partner_identity_country"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE', 'BLOCKED')", name=op.f("ck_business_partner_status")
        ),
        sa.CheckConstraint(
            "length(btrim(legal_name)) > 0", name=op.f("ck_business_partner_legal_name")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_business_partner_version_positive")),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["admin.company.id"],
            name=op.f("fk_business_partner_company_id_company"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("company_id", "id", name=op.f("pk_business_partner")),
        sa.UniqueConstraint(
            "company_id",
            "id",
            "identity_kind",
            "identity_country_code",
            "identity_value",
            name="uq_mdm_partner_holder",
        ),
        sa.UniqueConstraint(
            "company_id",
            "identity_country_code",
            "identity_kind",
            "identity_value",
            name="uq_mdm_partner_identity",
        ),
        schema="master_data",
    )
    op.create_index(
        "ix_mdm_partner_company_name",
        "business_partner",
        ["company_id", "legal_name", "id"],
        unique=False,
        schema="master_data",
    )
    op.create_index(
        "ix_mdm_partner_company_status",
        "business_partner",
        ["company_id", "status"],
        unique=False,
        schema="master_data",
    )
    op.create_table(
        "bank_account",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("holder_kind", sa.String(length=16), nullable=False),
        sa.Column("holder_country_code", sa.String(length=2), nullable=False),
        sa.Column("holder_value", sa.String(length=60), nullable=False),
        sa.Column("bank_code", sa.String(length=3), nullable=True),
        sa.Column("ispb", sa.String(length=8), nullable=True),
        sa.Column("branch_number", sa.String(length=5), nullable=False),
        sa.Column("account_number", sa.String(length=20), nullable=False),
        sa.Column("branch_digit", sa.String(length=1), nullable=False),
        sa.Column("account_digit", sa.String(length=2), nullable=False),
        sa.Column("account_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "account_digit ~ '^[A-Z0-9]{0,2}$'", name=op.f("ck_bank_account_account_digit")
        ),
        sa.CheckConstraint(
            "account_number ~ '^[0-9]{1,20}$'", name=op.f("ck_bank_account_account")
        ),
        sa.CheckConstraint(
            "account_type IN ('CHECKING','SAVINGS','PAYMENT')",
            name=op.f("ck_bank_account_account_type"),
        ),
        sa.CheckConstraint(
            "bank_code IS NULL OR bank_code ~ '^[0-9]{3}$'", name=op.f("ck_bank_account_compe")
        ),
        sa.CheckConstraint(
            "branch_digit ~ '^[A-Z0-9]?$'", name=op.f("ck_bank_account_branch_digit")
        ),
        sa.CheckConstraint("branch_number ~ '^[0-9]{1,5}$'", name=op.f("ck_bank_account_branch")),
        sa.CheckConstraint(
            "holder_country_code = 'BR' AND holder_kind IN ('CPF','CNPJ')",
            name=op.f("ck_bank_account_holder"),
        ),
        sa.CheckConstraint(
            "ispb IS NULL OR ispb ~ '^[A-Z0-9]{8}$'", name=op.f("ck_bank_account_ispb")
        ),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE')", name=op.f("ck_bank_account_status")),
        sa.CheckConstraint(
            "bank_code IS NOT NULL OR ispb IS NOT NULL", name=op.f("ck_bank_account_bank_identity")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_bank_account_version_positive")),
        sa.ForeignKeyConstraint(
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
        sa.PrimaryKeyConstraint("company_id", "id", name=op.f("pk_bank_account")),
        schema="master_data",
    )
    op.create_index(
        "ix_mdm_bank_partner",
        "bank_account",
        ["company_id", "partner_id", "status", "id"],
        unique=False,
        schema="master_data",
    )
    op.create_index(
        "uq_mdm_bank_compe",
        "bank_account",
        ["company_id", "bank_code", "branch_number", "account_number", "account_type"],
        unique=True,
        schema="master_data",
        postgresql_where=sa.text("bank_code IS NOT NULL"),
    )
    op.create_index(
        "uq_mdm_bank_ispb",
        "bank_account",
        ["company_id", "ispb", "branch_number", "account_number", "account_type"],
        unique=True,
        schema="master_data",
        postgresql_where=sa.text("ispb IS NOT NULL"),
    )
    op.create_table(
        "business_partner_role",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "role IN ('CUSTOMER','SUPPLIER','CARRIER','REPRESENTATIVE')",
            name=op.f("ck_business_partner_role_role"),
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "partner_id"],
            ["master_data.business_partner.company_id", "master_data.business_partner.id"],
            name="fk_mdm_role_partner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "company_id", "partner_id", "role", name=op.f("pk_business_partner_role")
        ),
        schema="master_data",
    )
    op.create_index(
        "ix_mdm_role_company_role",
        "business_partner_role",
        ["company_id", "role", "partner_id"],
        unique=False,
        schema="master_data",
    )
    op.create_table(
        "partner_address",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("address_use", sa.String(length=16), nullable=False),
        sa.Column("street", sa.String(length=200), nullable=False),
        sa.Column("number", sa.String(length=200), nullable=False),
        sa.Column("district", sa.String(length=200), nullable=False),
        sa.Column("city", sa.String(length=200), nullable=False),
        sa.Column("region", sa.String(length=200), nullable=False),
        sa.Column("postal_code", sa.String(length=20), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("complement", sa.String(length=200), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "address_use IN ('REGISTERED','BILLING','SHIPPING')",
            name=op.f("ck_partner_address_address_use"),
        ),
        sa.CheckConstraint(
            "country_code <> 'BR' OR (postal_code ~ '^[0-9]{8}$' AND region IN ('AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA','PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO'))",
            name=op.f("ck_partner_address_brazilian_address"),
        ),
        sa.CheckConstraint("country_code ~ '^[A-Z]{2}$'", name=op.f("ck_partner_address_country")),
        sa.CheckConstraint(
            "code = upper(btrim(code)) AND length(code) > 0", name=op.f("ck_partner_address_code")
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_partner_address_position")),
        sa.ForeignKeyConstraint(
            ["company_id", "partner_id"],
            ["master_data.business_partner.company_id", "master_data.business_partner.id"],
            name="fk_mdm_address_partner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("company_id", "id", name=op.f("pk_partner_address")),
        sa.UniqueConstraint("company_id", "partner_id", "code", name="uq_mdm_address_code"),
        sa.UniqueConstraint("company_id", "partner_id", "position", name="uq_mdm_address_position"),
        schema="master_data",
    )
    op.create_index(
        "ix_mdm_address_partner",
        "partner_address",
        ["company_id", "partner_id"],
        unique=False,
        schema="master_data",
    )
    op.create_index(
        "uq_mdm_address_primary",
        "partner_address",
        ["company_id", "partner_id", "address_use"],
        unique=True,
        schema="master_data",
        postgresql_where=sa.text("is_primary"),
    )
    op.create_table(
        "pix_key",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("bank_account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("value", sa.String(length=77), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('CPF','CNPJ','PHONE','EMAIL','EVP')", name=op.f("ck_pix_key_kind")
        ),
        sa.CheckConstraint("length(value) > 0", name=op.f("ck_pix_key_value")),
        sa.CheckConstraint("position >= 0", name=op.f("ck_pix_key_position")),
        sa.ForeignKeyConstraint(
            ["company_id", "bank_account_id"],
            ["master_data.bank_account.company_id", "master_data.bank_account.id"],
            name="fk_mdm_pix_bank",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "company_id", "bank_account_id", "kind", "value", name=op.f("pk_pix_key")
        ),
        sa.UniqueConstraint(
            "company_id", "bank_account_id", "position", name="uq_mdm_pix_position"
        ),
        sa.UniqueConstraint("company_id", "value", name="uq_mdm_pix_company_value"),
        schema="master_data",
    )
    op.execute("""
        CREATE FUNCTION master_data.require_partner_role() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE tenant uuid; partner uuid;
        BEGIN
            IF TG_TABLE_NAME = 'business_partner' THEN
                tenant := NEW.company_id; partner := NEW.id;
            ELSE
                tenant := OLD.company_id; partner := OLD.partner_id;
            END IF;
            IF EXISTS (SELECT 1 FROM master_data.business_partner
                       WHERE company_id = tenant AND id = partner)
               AND NOT EXISTS (SELECT 1 FROM master_data.business_partner_role
                               WHERE company_id = tenant AND partner_id = partner) THEN
                RAISE EXCEPTION 'A partner must retain a role' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER mdm_partner_requires_role
        AFTER INSERT OR UPDATE ON master_data.business_partner
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION master_data.require_partner_role()
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER mdm_partner_retains_role
        AFTER DELETE OR UPDATE ON master_data.business_partner_role
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION master_data.require_partner_role()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER mdm_partner_retains_role ON master_data.business_partner_role")
    op.execute("DROP TRIGGER mdm_partner_requires_role ON master_data.business_partner")
    op.execute("DROP FUNCTION master_data.require_partner_role()")
    op.drop_table("pix_key", schema="master_data")
    op.drop_index(
        "uq_mdm_address_primary",
        table_name="partner_address",
        schema="master_data",
        postgresql_where=sa.text("is_primary"),
    )
    op.drop_index("ix_mdm_address_partner", table_name="partner_address", schema="master_data")
    op.drop_table("partner_address", schema="master_data")
    op.drop_index(
        "ix_mdm_role_company_role", table_name="business_partner_role", schema="master_data"
    )
    op.drop_table("business_partner_role", schema="master_data")
    op.drop_index(
        "uq_mdm_bank_ispb",
        table_name="bank_account",
        schema="master_data",
        postgresql_where=sa.text("ispb IS NOT NULL"),
    )
    op.drop_index(
        "uq_mdm_bank_compe",
        table_name="bank_account",
        schema="master_data",
        postgresql_where=sa.text("bank_code IS NOT NULL"),
    )
    op.drop_index("ix_mdm_bank_partner", table_name="bank_account", schema="master_data")
    op.drop_table("bank_account", schema="master_data")
    op.drop_index(
        "ix_mdm_partner_company_status", table_name="business_partner", schema="master_data"
    )
    op.drop_index(
        "ix_mdm_partner_company_name", table_name="business_partner", schema="master_data"
    )
    op.drop_table("business_partner", schema="master_data")
    op.execute("DROP SCHEMA master_data")
