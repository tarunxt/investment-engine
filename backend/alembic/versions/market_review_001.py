"""Archive immutable editions of the Indian market review."""
import sqlalchemy as sa
from alembic import op

revision = "market_review_001"
down_revision = "jobs_admission_dispatch_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dashboard_market_reviews",
        sa.Column("edition_date", sa.Date(), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edition", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("dashboard_market_reviews")
