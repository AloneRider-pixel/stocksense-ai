"""users.plan: account plan scaffolding, no billing

Revision ID: 0009_account_plans
Revises: 0008_align_legacy_defaults

Adds a plan label to every account ("free" for all existing rows) so a future
paid tier has a place to live. There is deliberately no payment provider,
checkout, price, or entitlement logic here: nothing is for sale, and no
behaviour changes by plan yet.

- column absent (every database today): add it as NOT NULL DEFAULT 'free',
  which backfills existing rows in place;
- column present with the expected shape: verify and move on (idempotent);
- column present with any other shape: fail loudly instead of guessing.

downgrade() drops the column only when it still holds nothing but 'free';
if any row ever carries another plan, the downgrade refuses and the data
must be handled deliberately.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = "0009_account_plans"
down_revision = "0008_align_legacy_defaults"
branch_labels = None
depends_on = None

_EXPECTED_TYPE = "character varying(32)"


def _plan_column() -> dict | None:
    row = op.get_bind().execute(
        text(
            "SELECT data_type, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_name = 'users' AND column_name = 'plan'"
        )
    ).first()
    if row is None:
        return None
    return {"data_type": row[0], "is_nullable": row[1], "default": row[2]}


def upgrade() -> None:
    column = _plan_column()
    if column is None:
        op.add_column(
            "users",
            sa.Column(
                "plan",
                sa.String(32),
                nullable=False,
                server_default="free",
            ),
        )
        return
    if column["data_type"] != _EXPECTED_TYPE or column["is_nullable"] != "NO":
        raise RuntimeError(
            f"users.plan already exists with an unexpected shape {column!r}; refusing to guess."
        )


def downgrade() -> None:
    column = _plan_column()
    if column is None:
        return
    distinct = op.get_bind().execute(text("SELECT DISTINCT plan FROM users")).scalars().all()
    if distinct != ["free"]:
        raise RuntimeError(
            f"users.plan holds non-free plans {distinct!r}; dropping it would destroy billing state. Handle manually."
        )
    op.drop_column("users", "plan")
