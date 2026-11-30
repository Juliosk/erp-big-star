"""Append-only eSocial totalizers and closed-payroll reconciliation evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "esocial_return",
        sa.Column(
            "company_id",
            sa.Uuid(),
            sa.ForeignKey("admin.company.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.String(100), nullable=False),
        sa.Column("event_type", sa.String(6), nullable=False),
        sa.Column("assessment_period", sa.String(7), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("imported_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("company_id", "event_id", name="uq_payroll_esocial_event"),
        sa.CheckConstraint(
            "event_type IN ('S-5001','S-5002','S-5003','S-5011','S-5013')", name="event_type"
        ),
        sa.CheckConstraint("version = 1", name="immutable_version"),
        sa.CheckConstraint(
            "source_sha256 ~ '^[a-f0-9]{64}$' AND payload_hash ~ '^[a-f0-9]{64}$'", name="hash"
        ),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload"),
        schema="payroll",
    )
    op.create_index(
        "ix_payroll_esocial_period",
        "esocial_return",
        ["company_id", "assessment_period", "event_type", "id"],
        schema="payroll",
    )
    op.create_index(
        "ix_payroll_esocial_source",
        "esocial_return",
        ["company_id", "source_sha256"],
        schema="payroll",
    )
    op.create_table(
        "esocial_reconciliation",
        sa.Column(
            "company_id",
            sa.Uuid(),
            sa.ForeignKey("admin.company.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("competence", sa.Date(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("version = 1", name="immutable_version"),
        sa.CheckConstraint(
            "status IN ('MATCHED','INCOMPLETE','DISCREPANCY_DETECTED')", name="status"
        ),
        sa.CheckConstraint("extract(day from competence) = 1", name="competence"),
        sa.CheckConstraint(
            "payload_hash ~ '^[a-f0-9]{64}$' AND jsonb_typeof(payload) = 'object'", name="snapshot"
        ),
        schema="payroll",
    )
    op.create_index(
        "ix_payroll_esocial_reconciliation_period",
        "esocial_reconciliation",
        ["company_id", "competence", "created_at", "id"],
        schema="payroll",
    )
    op.create_table(
        "esocial_reconciliation_source",
        sa.Column("company_id", sa.Uuid(), primary_key=True),
        sa.Column("report_id", sa.Uuid(), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("return_id", sa.Uuid(), nullable=True),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["company_id", "report_id"],
            ["payroll.esocial_reconciliation.company_id", "payroll.esocial_reconciliation.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "return_id"],
            ["payroll.esocial_return.company_id", "payroll.esocial_return.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "batch_id"],
            ["payroll.payroll_batch.company_id", "payroll.payroll_batch.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "position >= 0 AND ((return_id IS NULL) <> (batch_id IS NULL))", name="source"
        ),
        schema="payroll",
    )
    for table in ("esocial_return", "esocial_reconciliation", "esocial_reconciliation_source"):
        op.execute(
            f"CREATE TRIGGER payroll_esocial_immutable BEFORE UPDATE OR DELETE ON payroll.{table} FOR EACH ROW EXECUTE FUNCTION payroll.reject_evidence_change()"
        )
        op.execute(
            f"CREATE TRIGGER payroll_esocial_no_truncate BEFORE TRUNCATE ON payroll.{table} FOR EACH STATEMENT EXECUTE FUNCTION payroll.reject_evidence_change()"
        )


def downgrade() -> None:
    op.drop_table("esocial_reconciliation_source", schema="payroll")
    op.drop_table("esocial_reconciliation", schema="payroll")
    op.drop_table("esocial_return", schema="payroll")
