"""unique slate key on prediction_records

Revision ID: 0010_forecast_slate_key
Revises: 0009_account_plans

Note: the file name keeps its original 0006_ prefix. The revision id and
parent are what Alembic reads, and this branch keeps the change additive
rather than deleting and re-adding the file.

Additive only: a nullable column plus a unique index. Existing rows keep NULL,
and NULLs do not collide in a unique index, so no historical row is rewritten,
deduplicated or deleted. Downgrade drops the index and the column, which is
also safe because nothing else reads the column.
"""

from alembic import op
import sqlalchemy as sa


revision = "0010_forecast_slate_key"
down_revision = "0009_account_plans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "prediction_records",
        sa.Column("slate_key", sa.String(length=96), nullable=True),
    )
    op.create_index(
        "uq_prediction_records_slate_key",
        "prediction_records",
        ["slate_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_prediction_records_slate_key", table_name="prediction_records")
    op.drop_column("prediction_records", "slate_key")
