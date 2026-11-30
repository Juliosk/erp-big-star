"""Dedicated M21 inbox, monotonic cursors and durable refresh jobs."""

import sqlalchemy as sa
from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inbox_event",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("message_id", sa.Uuid(), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("message_type", sa.String(100), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("payload_hash ~ '^[a-f0-9]{64}$'", name="ck_inbox_event_hash"),
        sa.CheckConstraint("outcome IN ('ACCEPTED','STALE')", name="ck_inbox_event_outcome"),
        schema="analytics_admin",
    )
    op.create_table(
        "source_cursor",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("source", sa.String(100), primary_key=True),
        sa.Column("aggregate_id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_source_cursor_version"),
        schema="analytics_admin",
    )
    op.create_table(
        "refresh_job",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("requested_version", sa.Integer(), nullable=False),
        sa.Column("completed_version", sa.Integer(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "period_end >= period_start AND requested_version >= 1 AND completed_version >= 0 AND completed_version <= requested_version",
            name="ck_refresh_job_versions",
        ),
        schema="analytics_admin",
    )
    op.create_index(
        "ix_analytics_refresh_pending",
        "refresh_job",
        ["company_id", "requested_version", "completed_version", "id"],
        schema="analytics_admin",
    )
    for table in ("inbox_event", "source_cursor", "refresh_job"):
        full = f"analytics_admin.{table}"
        op.execute(f"ALTER TABLE {full} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {full} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_scope ON {full} USING (company_id = nullif(current_setting('erp.analytics_company', true), '')::uuid) WITH CHECK (company_id = nullif(current_setting('erp.analytics_company', true), '')::uuid)"
        )
    op.execute(
        "CREATE TRIGGER m21_inbox_append_only BEFORE UPDATE OR DELETE ON analytics_admin.inbox_event FOR EACH ROW EXECUTE FUNCTION analytics_admin.reject_evidence_change()"
    )
    op.execute(
        "CREATE TRIGGER m21_inbox_no_truncate BEFORE TRUNCATE ON analytics_admin.inbox_event FOR EACH STATEMENT EXECUTE FUNCTION analytics_admin.reject_evidence_change()"
    )


def downgrade() -> None:
    for table in ("refresh_job", "source_cursor", "inbox_event"):
        op.drop_table(table, schema="analytics_admin")
