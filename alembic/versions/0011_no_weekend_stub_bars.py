"""delete weekend stub bars for the rolling markets (metals, FX)

Revision ID: 0011_no_weekend_stub_bars
Revises: 0010_forecast_slate_key

Twelve Data returns a bar for every UTC calendar day, so gold, silver and the
INR pairs were stored with a Saturday and a Sunday bar each week: the ticks
after Friday's 22:00 UTC close and the hour after the Sunday reopen. Stored as
sessions, they made the app report a Saturday as the latest session, measure
close-to-close moves across days the market was shut, and count stub bars in
indicators. The providers and the storage boundary now drop them, so this
removes the rows already written.

Only weekend-dated bars for the five rolling-market symbols are removed.
Equity and index rows are untouched, and no prediction, evaluation or account
row is read or written. Deletion is not reversible, which is why downgrade()
does nothing: the rows were vendor stubs, not observations worth restoring.
"""

from alembic import op
import sqlalchemy as sa


revision = "0011_no_weekend_stub_bars"
down_revision = "0010_forecast_slate_key"
branch_labels = None
depends_on = None

# Display symbols whose market never trades on a Saturday or Sunday.
ROLLING_MARKET_SYMBOLS = ("GOLD", "SILVER", "USDINR", "EURINR", "GBPINR")


def upgrade() -> None:
    op.execute(
        sa.text(
            'DELETE FROM market_bars '
            'WHERE symbol IN :symbols '
            'AND EXTRACT(DOW FROM "date") IN (0, 6)'
        ).bindparams(sa.bindparam("symbols", expanding=True, value=list(ROLLING_MARKET_SYMBOLS)))
    )


def downgrade() -> None:
    # The deleted rows were vendor weekend stubs; there is nothing to restore them from.
    pass
