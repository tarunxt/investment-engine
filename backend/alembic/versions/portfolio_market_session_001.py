"""Store the trading date independently of a portfolio snapshot's capture time."""

from alembic import op
import sqlalchemy as sa

revision = "portfolio_market_session_001"
down_revision = "portfolio_trade_order_ref_001"
branch_labels = None
depends_on = None

TABLES = ("zerodha_portfolio_snapshots", "indmoney_us_portfolio_snapshots")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("market_session_date", sa.Date(), nullable=True))


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_column(table, "market_session_date")
