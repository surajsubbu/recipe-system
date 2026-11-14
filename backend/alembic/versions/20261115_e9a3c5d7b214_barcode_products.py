"""remembered barcode products (scan once, instant next time)

Revision ID: e9a3c5d7b214
Revises: d4f8b2c61a90
Create Date: 2026-11-15

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e9a3c5d7b214"
down_revision = "d4f8b2c61a90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "barcode_products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("barcode", sa.String(32), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(100), nullable=True),
        sa.Column("category", sa.String(100), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("owner_id", "barcode", name="uq_barcode_owner_code"),
    )
    op.create_index("ix_barcode_products_id", "barcode_products", ["id"])
    op.create_index("ix_barcode_products_owner_id", "barcode_products", ["owner_id"])


def downgrade() -> None:
    op.drop_table("barcode_products")
