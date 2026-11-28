"""Persist REP provenance, attendance assessments and immutable time-bank entries.

Revision ID: 0063
Revises: 0062
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0063"
down_revision: str | None = "0062"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rep_employee_binding",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("rep_serial", sa.String(200), nullable=False),
        sa.Column("worker_id", sa.String(20), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("company_id", "rep_serial", "worker_id", "valid_from"),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("valid_until IS NULL OR valid_until >= valid_from", name="validity"),
        schema="hr",
    )
    op.create_table(
        "rep_import",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("rep_serial", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("original", sa.LargeBinary(), nullable=False),
        sa.Column("layout", sa.String(3), nullable=False),
        sa.PrimaryKeyConstraint("company_id", "rep_serial", "sha256"),
        sa.ForeignKeyConstraint(["company_id"], ["admin.company.id"], ondelete="RESTRICT"),
        schema="hr",
    )
    op.create_table(
        "attendance_assessment",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("competence", sa.Date(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("company_id", "employee_id", "competence"),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id", "competence"],
            [
                "hr.monthly_timesheet.company_id",
                "hr.monthly_timesheet.employee_id",
                "hr.monthly_timesheet.competence",
            ],
            ondelete="RESTRICT",
        ),
        schema="hr",
    )
    op.create_table(
        "time_bank_entry",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("competence", sa.Date(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("seconds", sa.Integer(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("agreement_reference", sa.String(200), nullable=False),
        sa.PrimaryKeyConstraint("company_id", "employee_id", "competence", "work_date"),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id", "competence"],
            [
                "hr.monthly_timesheet.company_id",
                "hr.monthly_timesheet.employee_id",
                "hr.monthly_timesheet.competence",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("seconds <> 0 AND expires_on >= work_date", name="entry"),
        schema="hr",
    )
    for table in ("rep_import", "time_bank_entry"):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON hr.{table}
            FOR EACH ROW EXECUTE FUNCTION hr.reject_evidence_mutation()
        """)
        op.execute(f"""
            CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON hr.{table}
            FOR EACH STATEMENT EXECUTE FUNCTION hr.reject_evidence_mutation()
        """)
    op.execute("""
        CREATE FUNCTION hr.guard_assessment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM hr.monthly_timesheet
                WHERE company_id=OLD.company_id AND employee_id=OLD.employee_id
                AND competence=OLD.competence AND closed_by IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'Closed assessment is immutable' USING ERRCODE='23514';
            END IF;
            IF TG_OP='DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER attendance_assessment_closed BEFORE UPDATE OR DELETE ON hr.attendance_assessment
        FOR EACH ROW EXECUTE FUNCTION hr.guard_assessment()
    """)
    op.execute("""
        CREATE TRIGGER attendance_assessment_no_truncate BEFORE TRUNCATE ON hr.attendance_assessment
        FOR EACH STATEMENT EXECUTE FUNCTION hr.reject_evidence_mutation()
    """)


def downgrade() -> None:
    for table in ("time_bank_entry", "attendance_assessment", "rep_import", "rep_employee_binding"):
        op.drop_table(table, schema="hr")
    op.execute("DROP FUNCTION hr.guard_assessment()")
