"""M21 release marker only: analytical tables live in a separate physical database.

Apply their independent chain with alembic -n analytics upgrade head.
No analytical tables or schemas are installed in the operational database.
"""

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
