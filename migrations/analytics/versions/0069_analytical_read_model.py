"""Frozen M21 read-model DDL in the physically separate analytical database."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None

TABLES = (
    "fact.evidence_snapshot",
    "semantic.projection",
    "semantic.kpi_snapshot",
    "analytics_admin.audit_log",
)


def upgrade() -> None:
    for schema in ("dim", "fact", "semantic", "analytics_admin"):
        op.execute(f"CREATE SCHEMA {schema}")
    op.create_table(
        "evidence_snapshot",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("period_end >= period_start", name="ck_evidence_snapshot_period"),
        sa.CheckConstraint("version = 1", name="ck_evidence_snapshot_immutable_version"),
        sa.CheckConstraint(
            "payload_hash ~ '^[a-f0-9]{64}$' AND jsonb_typeof(payload) = 'object'",
            name="ck_evidence_snapshot_payload",
        ),
        schema="fact",
    )
    op.create_index(
        "ix_evidence_period",
        "evidence_snapshot",
        ["company_id", "period_start", "period_end", "as_of"],
        schema="fact",
    )
    op.create_table(
        "projection",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_projection_version"),
        schema="semantic",
    )
    op.create_table(
        "kpi_snapshot",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("projection_id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "projection_id"],
            ["semantic.projection.company_id", "semantic.projection.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "evidence_id"],
            ["fact.evidence_snapshot.company_id", "fact.evidence_snapshot.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "version >= 1 AND period_end >= period_start", name="ck_kpi_snapshot_version_period"
        ),
        sa.CheckConstraint(
            "payload_hash ~ '^[a-f0-9]{64}$' AND jsonb_typeof(payload) = 'object'",
            name="ck_kpi_snapshot_payload",
        ),
        schema="semantic",
    )
    op.create_index(
        "ix_kpi_period",
        "kpi_snapshot",
        ["company_id", "period_start", "period_end", "as_of", "projection_id", "version"],
        schema="semantic",
    )
    op.create_table(
        "audit_log",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("projection_id", sa.Uuid(), nullable=True),
        sa.Column("projection_version", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "evidence_id"],
            ["fact.evidence_snapshot.company_id", "fact.evidence_snapshot.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "projection_id", "projection_version"],
            [
                "semantic.kpi_snapshot.company_id",
                "semantic.kpi_snapshot.projection_id",
                "semantic.kpi_snapshot.version",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "action IN ('EVIDENCE_IMPORTED','PROJECTION_CALCULATED')", name="ck_audit_log_action"
        ),
        sa.CheckConstraint("payload_hash ~ '^[a-f0-9]{64}$'", name="ck_audit_log_hash"),
        schema="analytics_admin",
    )
    op.create_index(
        "ix_analytics_audit_resource",
        "audit_log",
        ["company_id", "evidence_id", "created_at"],
        schema="analytics_admin",
    )
    op.execute("""CREATE FUNCTION analytics_admin.reject_evidence_change() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
        RAISE EXCEPTION 'M21 evidence is append-only' USING ERRCODE = '23514'; END $$""")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_scope ON {table}
            USING (company_id = nullif(current_setting('erp.analytics_company', true), '')::uuid)
            WITH CHECK (company_id = nullif(current_setting('erp.analytics_company', true), '')::uuid)""")
        if table != "semantic.projection":
            op.execute(
                f"CREATE TRIGGER m21_append_only BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION analytics_admin.reject_evidence_change()"
            )
            op.execute(
                f"CREATE TRIGGER m21_no_truncate BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION analytics_admin.reject_evidence_change()"
            )


def downgrade() -> None:
    for table in reversed(TABLES):
        schema, name = table.split(".")
        op.drop_table(name, schema=schema)
    op.execute("DROP FUNCTION analytics_admin.reject_evidence_change()")
    for schema in ("analytics_admin", "semantic", "fact", "dim"):
        op.execute(f"DROP SCHEMA {schema}")
