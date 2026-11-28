"""Persist company-bound M20 employment and immutable attendance evidence.

Revision ID: 0062
Revises: 0061
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0062"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.schema.CreateSchema("hr", if_not_exists=True))
    op.create_table(
        "employee",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("registration_number", sa.String(100), nullable=False),
        sa.Column("legal_name", sa.String(250), nullable=False),
        sa.Column("hired_on", sa.Date(), nullable=False),
        sa.Column("terminated_on", sa.Date(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("company_id", "employee_id"),
        sa.ForeignKeyConstraint(["company_id"], ["admin.company.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("length(btrim(registration_number)) > 0", name="registration"),
        sa.CheckConstraint("length(btrim(legal_name)) > 0", name="name"),
        sa.CheckConstraint(
            "terminated_on IS NULL OR terminated_on >= hired_on", name="employment_dates"
        ),
        sa.CheckConstraint("version >= 1", name="version"),
        schema="hr",
    )
    op.create_index(
        "uq_hr_employee_registration",
        "employee",
        ["company_id", "registration_number"],
        unique=True,
        schema="hr",
    )
    op.create_table(
        "work_schedule",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("company_id", "employee_id", "work_date"),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="snapshot"),
        sa.CheckConstraint("version >= 1", name="version"),
        schema="hr",
    )
    op.create_index(
        "ix_hr_work_schedule_date",
        "work_schedule",
        ["company_id", "work_date", "employee_id"],
        schema="hr",
    )
    op.create_table(
        "raw_clock_punch",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("rep_serial", sa.String(200), nullable=False),
        sa.Column("nsr", sa.BigInteger(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("company_id", "rep_serial", "nsr"),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("length(btrim(rep_serial)) > 0", name="rep_serial"),
        sa.CheckConstraint("nsr >= 1", name="nsr"),
        sa.CheckConstraint("date_trunc('second', occurred_at) = occurred_at", name="whole_seconds"),
        schema="hr",
    )
    op.create_index(
        "ix_hr_punch_employee_instant",
        "raw_clock_punch",
        ["company_id", "employee_id", "occurred_at", "nsr"],
        schema="hr",
    )
    op.create_table(
        "monthly_timesheet",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("competence", sa.Date(), nullable=False),
        sa.Column("prepared_by", sa.Uuid(), nullable=False),
        sa.Column("adjusted_by", postgresql.JSONB(), nullable=False),
        sa.Column("closed_by", sa.Uuid(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("company_id", "employee_id", "competence"),
        sa.ForeignKeyConstraint(
            ["company_id", "employee_id"],
            ["hr.employee.company_id", "hr.employee.employee_id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("extract(day FROM competence) = 1", name="competence"),
        sa.CheckConstraint("version >= 1", name="version"),
        sa.CheckConstraint("jsonb_typeof(snapshot) = 'object'", name="snapshot"),
        sa.CheckConstraint("jsonb_typeof(adjusted_by) = 'array'", name="adjustment_authors"),
        sa.CheckConstraint(
            "closed_by IS NULL OR (closed_by <> prepared_by "
            "AND NOT (adjusted_by @> jsonb_build_array(closed_by::text)))",
            name="sod",
        ),
        schema="hr",
    )
    op.create_index(
        "ix_hr_timesheet_competence",
        "monthly_timesheet",
        ["company_id", "competence", "closed_by"],
        schema="hr",
    )
    op.execute("""
        CREATE FUNCTION hr.reject_evidence_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'HR attendance evidence is immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER raw_clock_punch_immutable
        BEFORE UPDATE OR DELETE ON hr.raw_clock_punch
        FOR EACH ROW EXECUTE FUNCTION hr.reject_evidence_mutation()
    """)
    op.execute("""
        CREATE TRIGGER raw_clock_punch_no_truncate
        BEFORE TRUNCATE ON hr.raw_clock_punch
        FOR EACH STATEMENT EXECUTE FUNCTION hr.reject_evidence_mutation()
    """)
    op.execute("""
        CREATE FUNCTION hr.guard_timesheet_revision() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.closed_by IS NOT NULL THEN
                RAISE EXCEPTION 'Closed timesheet is immutable' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF (NEW.company_id, NEW.employee_id, NEW.competence)
                    IS DISTINCT FROM (OLD.company_id, OLD.employee_id, OLD.competence)
                    OR NEW.version <> OLD.version + 1 THEN
                    RAISE EXCEPTION 'Invalid timesheet revision' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            RETURN OLD;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER monthly_timesheet_revision
        BEFORE UPDATE OR DELETE ON hr.monthly_timesheet
        FOR EACH ROW EXECUTE FUNCTION hr.guard_timesheet_revision()
    """)
    op.execute("""
        CREATE TRIGGER monthly_timesheet_no_truncate
        BEFORE TRUNCATE ON hr.monthly_timesheet
        FOR EACH STATEMENT EXECUTE FUNCTION hr.reject_evidence_mutation()
    """)


def downgrade() -> None:
    op.drop_table("monthly_timesheet", schema="hr")
    op.drop_table("raw_clock_punch", schema="hr")
    op.drop_table("work_schedule", schema="hr")
    op.drop_table("employee", schema="hr")
    op.execute("DROP FUNCTION hr.guard_timesheet_revision()")
    op.execute("DROP FUNCTION hr.reject_evidence_mutation()")
    op.execute(sa.schema.DropSchema("hr"))
