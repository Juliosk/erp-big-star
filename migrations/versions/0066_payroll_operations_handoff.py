"""Payroll operations, independent approvals, review recovery and M12 handoff receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

_ORIGINAL_BATCH_GUARD = "CREATE OR REPLACE FUNCTION payroll.guard_batch() RETURNS trigger LANGUAGE plpgsql AS $$\n        BEGIN\n            IF TG_OP = 'DELETE' THEN\n                IF OLD.status <> 'DRAFT' THEN\n                    RAISE EXCEPTION 'payroll_immutable: submitted batch' USING ERRCODE = '23514';\n                END IF;\n                RETURN OLD;\n            END IF;\n            IF TG_OP = 'UPDATE' THEN\n                IF OLD.status = 'CLOSED' THEN\n                    RAISE EXCEPTION 'payroll_immutable: closed batch' USING ERRCODE = '23514';\n                END IF;\n                IF NEW.company_id <> OLD.company_id OR NEW.id <> OLD.id\n                    OR NEW.competence <> OLD.competence OR NEW.prepared_by <> OLD.prepared_by\n                    OR NEW.version <= OLD.version OR NOT NEW.contributors @> OLD.contributors\n                    OR (OLD.status = 'PENDING_APPROVAL' AND NEW.status <> 'CLOSED')\n                    OR (OLD.status = 'DRAFT' AND NEW.status = 'CLOSED') THEN\n                    RAISE EXCEPTION 'payroll_immutable: invalid transition or lost history' USING ERRCODE = '23514';\n                END IF;\n            ELSIF NEW.status <> 'DRAFT' OR NEW.version <> 1 THEN\n                RAISE EXCEPTION 'payroll_immutable: new batch must be draft revision 1' USING ERRCODE = '23514';\n            END IF;\n            IF jsonb_typeof(NEW.contributors) <> 'array'\n                OR NOT NEW.contributors @> jsonb_build_array(NEW.prepared_by::text) THEN\n                RAISE EXCEPTION 'payroll_immutable: missing preparation history' USING ERRCODE = '23514';\n            END IF;\n            IF NEW.status <> 'DRAFT' AND NOT EXISTS (\n                SELECT 1 FROM payroll.batch_stub WHERE company_id = NEW.company_id AND batch_id = NEW.id\n            ) THEN\n                RAISE EXCEPTION 'payroll_immutable: empty submitted batch' USING ERRCODE = '23514';\n            END IF;\n            IF NEW.status <> 'DRAFT' AND EXISTS (\n                SELECT 1 FROM payroll.batch_stub member\n                JOIN payroll.pay_stub slip ON slip.company_id = member.company_id AND slip.id = member.stub_id\n                WHERE member.company_id = NEW.company_id AND member.batch_id = NEW.id AND (\n                    NOT NEW.contributors @> jsonb_build_array(slip.payload #>> '{fields,source,fields,prepared_by,$uuid}')\n                    OR jsonb_typeof(slip.payload #> '{fields,source,fields,variables,$tuple}') IS DISTINCT FROM 'array'\n                    OR EXISTS (\n                        SELECT 1 FROM jsonb_array_elements(slip.payload #> '{fields,source,fields,variables,$tuple}') variable\n                        WHERE NOT NEW.contributors @> jsonb_build_array(variable #>> '{fields,authored_by,$uuid}')\n                    )\n                )\n            ) THEN\n                RAISE EXCEPTION 'payroll_immutable: missing payslip preparation authors' USING ERRCODE = '23514';\n            END IF;\n            IF NEW.status = 'CLOSED' AND (NEW.closed_by = NEW.prepared_by\n                OR NEW.contributors @> jsonb_build_array(NEW.closed_by::text)) THEN\n                RAISE EXCEPTION 'payroll_immutable: SOD_VIOLATION' USING ERRCODE = '23514';\n            END IF;\n            RETURN NEW;\n        END $$"
_UPDATED_BATCH_GUARD = "CREATE OR REPLACE FUNCTION payroll.guard_batch() RETURNS trigger LANGUAGE plpgsql AS $$\n        BEGIN\n            IF TG_OP = 'DELETE' THEN\n                IF OLD.status <> 'DRAFT' THEN\n                    RAISE EXCEPTION 'payroll_immutable: submitted batch' USING ERRCODE = '23514';\n                END IF;\n                RETURN OLD;\n            END IF;\n            IF TG_OP = 'UPDATE' THEN\n                IF OLD.status = 'CLOSED' THEN\n                    RAISE EXCEPTION 'payroll_immutable: closed batch' USING ERRCODE = '23514';\n                END IF;\n                IF NEW.company_id <> OLD.company_id OR NEW.id <> OLD.id\n                    OR NEW.competence <> OLD.competence OR NEW.prepared_by <> OLD.prepared_by\n                    OR NEW.version <= OLD.version OR NOT NEW.contributors @> OLD.contributors\n                    OR (OLD.status = 'PENDING_APPROVAL' AND NEW.status NOT IN ('CLOSED','DRAFT'))\n                    OR (OLD.status = 'DRAFT' AND NEW.status = 'CLOSED') THEN\n                    RAISE EXCEPTION 'payroll_immutable: invalid transition or lost history' USING ERRCODE = '23514';\n                END IF;\n            ELSIF NEW.status <> 'DRAFT' OR NEW.version <> 1 THEN\n                RAISE EXCEPTION 'payroll_immutable: new batch must be draft revision 1' USING ERRCODE = '23514';\n            END IF;\n            IF jsonb_typeof(NEW.contributors) <> 'array'\n                OR NOT NEW.contributors @> jsonb_build_array(NEW.prepared_by::text) THEN\n                RAISE EXCEPTION 'payroll_immutable: missing preparation history' USING ERRCODE = '23514';\n            END IF;\n            IF NEW.status <> 'DRAFT' AND NOT EXISTS (\n                SELECT 1 FROM payroll.batch_stub WHERE company_id = NEW.company_id AND batch_id = NEW.id\n            ) THEN\n                RAISE EXCEPTION 'payroll_immutable: empty submitted batch' USING ERRCODE = '23514';\n            END IF;\n            IF NEW.status <> 'DRAFT' AND EXISTS (\n                SELECT 1 FROM payroll.batch_stub member\n                JOIN payroll.pay_stub slip ON slip.company_id = member.company_id AND slip.id = member.stub_id\n                WHERE member.company_id = NEW.company_id AND member.batch_id = NEW.id AND (\n                    NOT NEW.contributors @> jsonb_build_array(slip.payload #>> '{fields,source,fields,prepared_by,$uuid}')\n                    OR jsonb_typeof(slip.payload #> '{fields,source,fields,variables,$tuple}') IS DISTINCT FROM 'array'\n                    OR EXISTS (\n                        SELECT 1 FROM jsonb_array_elements(slip.payload #> '{fields,source,fields,variables,$tuple}') variable\n                        WHERE NOT NEW.contributors @> jsonb_build_array(variable #>> '{fields,authored_by,$uuid}')\n                    )\n                )\n            ) THEN\n                RAISE EXCEPTION 'payroll_immutable: missing payslip preparation authors' USING ERRCODE = '23514';\n            END IF;\n            IF NEW.status = 'CLOSED' AND (NEW.closed_by = NEW.prepared_by\n                OR NEW.contributors @> jsonb_build_array(NEW.closed_by::text)) THEN\n                RAISE EXCEPTION 'payroll_immutable: SOD_VIOLATION' USING ERRCODE = '23514';\n            END IF;\n            RETURN NEW;\n        END $$"


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_business_partner_role_role"),
        "business_partner_role",
        schema="master_data",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_business_partner_role_role"),
        "business_partner_role",
        "role IN ('CUSTOMER', 'SUPPLIER', 'CARRIER', 'REPRESENTATIVE', 'EMPLOYEE')",
        schema="master_data",
    )
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "payroll_payment_request",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("source_event_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("stub_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status = 'PENDING_APPROVAL'", name=op.f("ck_payroll_payment_request_status")
        ),
        sa.CheckConstraint("version = 1", name=op.f("ck_payroll_payment_request_version")),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["admin.company.id"],
            name=op.f("fk_payroll_payment_request_company_id_company"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "company_id", "request_id", name=op.f("pk_payroll_payment_request")
        ),
        sa.UniqueConstraint("company_id", "batch_id", "stub_id", name="uq_finance_payroll_source"),
        sa.UniqueConstraint("company_id", "source_event_id", name="uq_finance_payroll_event"),
        schema="finance",
    )
    op.create_table(
        "operational_revision",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("prepared_by", sa.Uuid(), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("contributors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'APPROVED') = (approved_by IS NOT NULL)",
            name=op.f("ck_operational_revision_approval"),
        ),
        sa.CheckConstraint(
            "kind IN ('ENROLLMENT','CLASSIFICATION','VARIABLE')",
            name=op.f("ck_operational_revision_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT','APPROVED')", name=op.f("ck_operational_revision_status")
        ),
        sa.CheckConstraint(
            "approved_by IS NULL OR approved_by <> prepared_by",
            name=op.f("ck_operational_revision_sod"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_operational_revision_version")),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["admin.company.id"],
            name=op.f("fk_operational_revision_company_id_company"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "company_id", "kind", "id", "version", name=op.f("pk_operational_revision")
        ),
        schema="payroll",
    )
    op.create_index(
        "ix_payroll_operations_latest",
        "operational_revision",
        ["company_id", "kind", "id", "version"],
        unique=False,
        schema="payroll",
    )
    op.create_table(
        "calculation_binding",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("stub_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("enrollment_kind", sa.String(length=24), nullable=False),
        sa.Column("enrollment_version", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("classification_kind", sa.String(length=24), nullable=False),
        sa.Column("classification_version", sa.Integer(), nullable=True),
        sa.Column("history_reference", sa.String(length=250), nullable=False),
        sa.CheckConstraint(
            "enrollment_kind = 'ENROLLMENT' AND classification_kind = 'CLASSIFICATION'",
            name=op.f("ck_calculation_binding_kinds"),
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "classification_kind", "event_id", "classification_version"],
            [
                "payroll.operational_revision.company_id",
                "payroll.operational_revision.kind",
                "payroll.operational_revision.id",
                "payroll.operational_revision.version",
            ],
            name="fk_payroll_calculation_classification",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "enrollment_kind", "employee_id", "enrollment_version"],
            [
                "payroll.operational_revision.company_id",
                "payroll.operational_revision.kind",
                "payroll.operational_revision.id",
                "payroll.operational_revision.version",
            ],
            name="fk_payroll_calculation_enrollment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "event_id"],
            ["payroll.time_period_inbox.company_id", "payroll.time_period_inbox.event_id"],
            name=op.f("fk_calculation_binding_company_id_time_period_inbox"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            name=op.f("fk_calculation_binding_company_id_pay_stub"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("company_id", "stub_id", name=op.f("pk_calculation_binding")),
        schema="payroll",
    )
    op.create_table(
        "payment_handoff",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("stub_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "batch_id"],
            ["payroll.payroll_batch.company_id", "payroll.payroll_batch.id"],
            name=op.f("fk_payment_handoff_company_id_payroll_batch"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            name=op.f("fk_payment_handoff_company_id_pay_stub"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("company_id", "stub_id", name=op.f("pk_payment_handoff")),
        sa.UniqueConstraint("company_id", "request_id", name="uq_payroll_payment_request"),
        schema="payroll",
    )
    op.create_table(
        "period_assignment",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("competence", sa.Date(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("stub_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "batch_id"],
            ["payroll.payroll_batch.company_id", "payroll.payroll_batch.id"],
            name=op.f("fk_period_assignment_company_id_payroll_batch"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "event_id"],
            ["payroll.time_period_inbox.company_id", "payroll.time_period_inbox.event_id"],
            name=op.f("fk_period_assignment_company_id_time_period_inbox"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "stub_id"],
            ["payroll.pay_stub.company_id", "payroll.pay_stub.id"],
            name=op.f("fk_period_assignment_company_id_pay_stub"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("company_id", "event_id", name=op.f("pk_period_assignment")),
        sa.UniqueConstraint(
            "company_id",
            "employee_id",
            "competence",
            name="uq_payroll_employee_competence_assignment",
        ),
        schema="payroll",
    )
    # ### end Alembic commands ###
    op.execute(_UPDATED_BATCH_GUARD)
    _install_guards()


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM master_data.business_partner_role WHERE role = 'EMPLOYEE') THEN
        RAISE EXCEPTION 'Remove EMPLOYEE role references through approved MDM operations before downgrade';
      END IF;
    END $$""")
    _drop_guards()
    op.execute(_ORIGINAL_BATCH_GUARD)
    op.drop_table("period_assignment", schema="payroll")
    op.drop_table("payment_handoff", schema="payroll")
    op.drop_table("calculation_binding", schema="payroll")
    op.drop_table("operational_revision", schema="payroll")
    op.drop_table("payroll_payment_request", schema="finance")
    op.drop_constraint(
        op.f("ck_business_partner_role_role"),
        "business_partner_role",
        schema="master_data",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_business_partner_role_role"),
        "business_partner_role",
        "role IN ('CUSTOMER', 'SUPPLIER', 'CARRIER', 'REPRESENTATIVE')",
        schema="master_data",
    )


def _install_guards() -> None:
    for table in ("operational_revision", "calculation_binding", "payment_handoff"):
        op.execute(
            f"CREATE TRIGGER payroll_immutable BEFORE UPDATE OR DELETE ON payroll.{table} FOR EACH ROW EXECUTE FUNCTION payroll.reject_evidence_change()"
        )
        op.execute(
            f"CREATE TRIGGER payroll_no_truncate BEFORE TRUNCATE ON payroll.{table} FOR EACH STATEMENT EXECUTE FUNCTION payroll.reject_evidence_change()"
        )
    op.execute("""
        CREATE FUNCTION payroll.guard_operational_revision() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE previous payroll.operational_revision%ROWTYPE;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended('payroll:' || NEW.company_id::text || ':' || NEW.kind || ':' || NEW.id::text, 0));
            SELECT * INTO previous FROM payroll.operational_revision
                WHERE company_id=NEW.company_id AND kind=NEW.kind AND id=NEW.id ORDER BY version DESC LIMIT 1;
            IF NEW.version <> coalesce(previous.version,0)+1 THEN
                RAISE EXCEPTION 'Payroll revision changed' USING ERRCODE='23505';
            END IF;
            IF previous.version IS NULL AND NEW.status <> 'DRAFT' THEN
                RAISE EXCEPTION 'Payroll approval requires a prepared revision' USING ERRCODE='23514';
            END IF;
            IF jsonb_typeof(NEW.contributors) <> 'array' OR NOT NEW.contributors @> jsonb_build_array(NEW.prepared_by::text)
                OR (previous.version IS NOT NULL AND (NEW.prepared_by <> previous.prepared_by OR NOT NEW.contributors @> previous.contributors)) THEN
                RAISE EXCEPTION 'payroll_immutable: preparation history' USING ERRCODE='23514';
            END IF;
            IF NEW.status='APPROVED' AND (previous.status <> 'DRAFT' OR NEW.payload <> previous.payload
                OR NEW.contributors <> previous.contributors OR NEW.contributors @> jsonb_build_array(NEW.approved_by::text)) THEN
                RAISE EXCEPTION 'payroll_immutable: SOD_VIOLATION or changed approval input' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER payroll_revision_governance BEFORE INSERT ON payroll.operational_revision FOR EACH ROW EXECUTE FUNCTION payroll.guard_operational_revision()"
    )
    op.execute("""
        CREATE FUNCTION payroll.guard_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE state text; source payroll.time_period_inbox%ROWTYPE;
        BEGIN
            IF TG_OP='DELETE' THEN
                SELECT status INTO state FROM payroll.payroll_batch WHERE company_id=OLD.company_id AND id=OLD.batch_id FOR UPDATE;
                IF state IS NOT NULL AND state <> 'DRAFT' THEN RAISE EXCEPTION 'payroll_immutable: submitted period assignment' USING ERRCODE='23514'; END IF;
                RETURN OLD;
            END IF;
            SELECT status INTO state FROM payroll.payroll_batch WHERE company_id=NEW.company_id AND id=NEW.batch_id FOR UPDATE;
            IF state IS DISTINCT FROM 'DRAFT' THEN RAISE EXCEPTION 'payroll_immutable: period assignment requires draft payroll' USING ERRCODE='23514'; END IF;
            IF TG_OP='UPDATE' AND (NEW.company_id<>OLD.company_id OR NEW.batch_id<>OLD.batch_id OR NEW.employee_id<>OLD.employee_id OR NEW.competence<>OLD.competence) THEN
                RAISE EXCEPTION 'payroll_immutable: period scope' USING ERRCODE='23514';
            END IF;
            SELECT * INTO source FROM payroll.time_period_inbox WHERE company_id=NEW.company_id AND event_id=NEW.event_id;
            IF source.employee_id IS DISTINCT FROM NEW.employee_id OR source.competence IS DISTINCT FROM NEW.competence
                OR NOT EXISTS (SELECT 1 FROM payroll.calculation_binding WHERE company_id=NEW.company_id AND stub_id=NEW.stub_id AND event_id=NEW.event_id AND employee_id=NEW.employee_id) THEN
                RAISE EXCEPTION 'payroll_immutable: assignment differs from calculated source' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER payroll_assignment_governance BEFORE INSERT OR UPDATE OR DELETE ON payroll.period_assignment FOR EACH ROW EXECUTE FUNCTION payroll.guard_assignment()"
    )
    op.execute(
        "CREATE TRIGGER payroll_no_truncate BEFORE TRUNCATE ON payroll.period_assignment FOR EACH STATEMENT EXECUTE FUNCTION payroll.reject_evidence_change()"
    )
    op.execute("""
        CREATE FUNCTION payroll.guard_handoff() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS(SELECT 1 FROM payroll.payroll_batch b JOIN payroll.batch_stub s ON s.company_id=b.company_id AND s.batch_id=b.id
                WHERE b.company_id=NEW.company_id AND b.id=NEW.batch_id AND b.status='CLOSED' AND s.stub_id=NEW.stub_id)
                OR NEW.payload->>'stub_id' IS DISTINCT FROM NEW.stub_id::text
                OR NEW.payload->>'batch_id' IS DISTINCT FROM NEW.batch_id::text
                OR NEW.payload->>'company_id' IS DISTINCT FROM NEW.company_id::text
                OR NEW.payload->>'request_id' IS DISTINCT FROM NEW.request_id::text THEN
                RAISE EXCEPTION 'payroll_immutable: payment source is not independently closed' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER payroll_handoff_governance BEFORE INSERT ON payroll.payment_handoff FOR EACH ROW EXECUTE FUNCTION payroll.guard_handoff()"
    )
    op.execute("""
        CREATE FUNCTION finance.reject_payroll_request_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'finance payroll receipt is immutable' USING ERRCODE='23514'; END $$
    """)
    op.execute(
        "CREATE TRIGGER finance_payroll_immutable BEFORE UPDATE OR DELETE ON finance.payroll_payment_request FOR EACH ROW EXECUTE FUNCTION finance.reject_payroll_request_change()"
    )
    op.execute(
        "CREATE TRIGGER finance_payroll_no_truncate BEFORE TRUNCATE ON finance.payroll_payment_request FOR EACH STATEMENT EXECUTE FUNCTION finance.reject_payroll_request_change()"
    )


def _drop_guards() -> None:
    for table in ("operational_revision", "calculation_binding", "payment_handoff"):
        op.execute(f"DROP TRIGGER payroll_immutable ON payroll.{table}")
        op.execute(f"DROP TRIGGER payroll_no_truncate ON payroll.{table}")
    op.execute("DROP TRIGGER payroll_revision_governance ON payroll.operational_revision")
    op.execute("DROP TRIGGER payroll_assignment_governance ON payroll.period_assignment")
    op.execute("DROP TRIGGER payroll_no_truncate ON payroll.period_assignment")
    op.execute("DROP TRIGGER payroll_handoff_governance ON payroll.payment_handoff")
    op.execute("DROP FUNCTION payroll.guard_operational_revision()")
    op.execute("DROP FUNCTION payroll.guard_assignment()")
    op.execute("DROP FUNCTION payroll.guard_handoff()")
    op.execute("DROP TRIGGER finance_payroll_immutable ON finance.payroll_payment_request")
    op.execute("DROP TRIGGER finance_payroll_no_truncate ON finance.payroll_payment_request")
    op.execute("DROP FUNCTION finance.reject_payroll_request_change()")
