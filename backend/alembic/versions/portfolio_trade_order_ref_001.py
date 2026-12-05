"""Retain broker order references for verified purchase attribution.

Revision ID: portfolio_trade_order_ref_001
Revises: portfolio_trades_001
"""

import sqlalchemy as sa
from alembic import op

revision = "portfolio_trade_order_ref_001"
down_revision = "portfolio_trades_001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("portfolio_trades", sa.Column("broker_order_id", sa.String(128)))


def downgrade():
    op.drop_column("portfolio_trades", "broker_order_id")
