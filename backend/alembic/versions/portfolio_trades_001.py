"""Store broker fills for buy history.

Revision ID: portfolio_trades_001
Revises: bottom_fishing_inputs_001
"""

import sqlalchemy as sa
from alembic import op

revision = "portfolio_trades_001"
down_revision = "bottom_fishing_inputs_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portfolio_trades",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("market", sa.String(5), primary_key=True),
        sa.Column("trade_key", sa.String(64), primary_key=True),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("exchange", sa.String(12), nullable=False),
        sa.Column("isin", sa.String(12)),
        sa.Column("trade_date", sa.Date, nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True)),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("quantity", sa.Numeric(28, 12), nullable=False),
        sa.Column("price", sa.Numeric(28, 12), nullable=False),
    )
    op.create_index("ix_portfolio_trades_owner_listing", "portfolio_trades", ["user_id", "market", "symbol"])
    op.create_index("ix_portfolio_trades_owner_isin", "portfolio_trades", ["user_id", "market", "isin"])


def downgrade():
    op.drop_table("portfolio_trades")
