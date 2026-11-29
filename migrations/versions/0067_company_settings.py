"""Company settings with encrypted material and append-only masked revisions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS configuration")
    op.create_table(
        "company_settings",
        sa.Column(
            "company_id",
            sa.Uuid(),
            sa.ForeignKey("admin.company.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("setting_group", sa.String(32), primary_key=True),
        sa.Column("values", pg.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.CheckConstraint(
            "setting_group IN ('general','sales-billing','purchasing-finance','hr-payroll','integrations','connectivity')",
            name="setting_group",
        ),
        sa.CheckConstraint("jsonb_typeof(values) = 'object'", name="values_object"),
        schema="configuration",
    )
    op.create_index(
        "ix_settings_company_updated",
        "company_settings",
        ["company_id", "updated_at"],
        schema="configuration",
    )
    op.create_table(
        "settings_revision",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("setting_group", sa.String(32), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("snapshot", pg.JSONB(), nullable=False),
        sa.Column("changed_keys", pg.JSONB(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "setting_group"],
            [
                "configuration.company_settings.company_id",
                "configuration.company_settings.setting_group",
            ],
            name="fk_settings_revision_root",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("company_id", "id", name="uq_settings_revision_id"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.CheckConstraint("length(btrim(reason)) BETWEEN 8 AND 500", name="reason"),
        sa.CheckConstraint(
            "jsonb_typeof(snapshot) = 'object' AND jsonb_typeof(changed_keys) = 'array'",
            name="snapshot_shape",
        ),
        schema="configuration",
    )
    op.create_index(
        "ix_settings_revision_history",
        "settings_revision",
        ["company_id", "setting_group", "created_at"],
        schema="configuration",
    )
    op.create_table(
        "settings_secret",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("setting_group", sa.String(32), primary_key=True),
        sa.Column("secret_key", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("key_id", sa.String(64), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "setting_group"],
            [
                "configuration.company_settings.company_id",
                "configuration.company_settings.setting_group",
            ],
            name="fk_settings_secret_root",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.CheckConstraint(
            "octet_length(nonce) = 12 AND octet_length(ciphertext) > 16", name="cipher_shape"
        ),
        sa.CheckConstraint(
            "(setting_group = 'integrations' AND secret_key IN ('access_token','refresh_token','client_secret')) OR (setting_group = 'connectivity' AND secret_key = 'password')",
            name="secret_catalog",
        ),
        schema="configuration",
    )
    op.execute("""CREATE FUNCTION configuration.reject_evidence_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'settings evidence is append-only' USING ERRCODE='23514'; END $$""")
    op.execute(
        "CREATE TRIGGER settings_revision_immutable BEFORE UPDATE OR DELETE ON configuration.settings_revision FOR EACH ROW EXECUTE FUNCTION configuration.reject_evidence_change()"
    )
    op.execute(
        "CREATE TRIGGER settings_revision_no_truncate BEFORE TRUNCATE ON configuration.settings_revision FOR EACH STATEMENT EXECUTE FUNCTION configuration.reject_evidence_change()"
    )
    op.execute("""CREATE FUNCTION configuration.guard_root() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'settings revisions must be preserved' USING ERRCODE='23514'; END IF;
            IF TG_OP='UPDATE' AND (NEW.company_id<>OLD.company_id OR NEW.setting_group<>OLD.setting_group OR NEW.version<>OLD.version+1) THEN
                RAISE EXCEPTION 'settings revision conflict' USING ERRCODE='23514';
            ELSIF TG_OP='INSERT' AND NEW.version<>1 THEN
                RAISE EXCEPTION 'settings must start at revision one' USING ERRCODE='23514';
            END IF;
            IF NEW.setting_group IN ('integrations','connectivity') AND (NEW.values ?| ARRAY['access_token','refresh_token','client_secret','password']) THEN
                RAISE EXCEPTION 'secrets require encrypted storage' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$""")
    op.execute(
        "CREATE TRIGGER settings_root_version BEFORE INSERT OR UPDATE OR DELETE ON configuration.company_settings FOR EACH ROW EXECUTE FUNCTION configuration.guard_root()"
    )


def downgrade() -> None:
    op.drop_table("settings_secret", schema="configuration")
    op.drop_table("settings_revision", schema="configuration")
    op.drop_table("company_settings", schema="configuration")
    op.execute("DROP FUNCTION configuration.guard_root()")
    op.execute("DROP FUNCTION configuration.reject_evidence_change()")
    op.execute("DROP SCHEMA configuration")
