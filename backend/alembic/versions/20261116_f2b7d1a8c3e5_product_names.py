"""product names on pantry/shopping items and remembered barcodes

Revision ID: f2b7d1a8c3e5
Revises: e9a3c5d7b214
Create Date: 2026-11-16

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f2b7d1a8c3e5"
down_revision = "e9a3c5d7b214"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pantry_items", sa.Column("products", sa.JSON(), nullable=True))
    op.add_column("barcode_products", sa.Column("product_name", sa.String(500), nullable=True))
    op.add_column("shopping_items", sa.Column("product_name", sa.String(500), nullable=True))
    op.add_column(
        "shopping_items",
        sa.Column("in_pantry", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("shopping_items", "in_pantry")
    op.drop_column("shopping_items", "product_name")
    op.drop_column("barcode_products", "product_name")
    op.drop_column("pantry_items", "products")
