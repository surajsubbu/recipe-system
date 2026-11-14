"""shopping item sources (recipe traceability) and ingredient parent names

Revision ID: c7e2a9f41b3d
Revises: a1b2c3d4e5f6
Create Date: 2026-10-28

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c7e2a9f41b3d"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ingredients", sa.Column("parent_name", sa.String(500), nullable=True))
    op.add_column("shopping_items", sa.Column("parent_name", sa.String(500), nullable=True))

    op.create_table(
        "shopping_item_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("shopping_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(100), nullable=True),
        sa.Column("ingredient_name", sa.String(500), nullable=True),
    )
    op.create_index("ix_shopping_item_sources_id", "shopping_item_sources", ["id"])
    op.create_index("ix_shopping_item_sources_item_id", "shopping_item_sources", ["item_id"])
    op.create_index("ix_shopping_item_sources_recipe_id", "shopping_item_sources", ["recipe_id"])

    # Existing items only remember the recipe that first created them
    op.execute(
        "INSERT INTO shopping_item_sources (item_id, recipe_id, amount, unit, ingredient_name) "
        "SELECT id, recipe_id, amount, unit, name FROM shopping_items WHERE recipe_id IS NOT NULL"
    )
    op.drop_column("shopping_items", "recipe_id")


def downgrade() -> None:
    op.add_column(
        "shopping_items",
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True),
    )
    op.execute(
        "UPDATE shopping_items SET recipe_id = s.recipe_id FROM ("
        "  SELECT item_id, MIN(recipe_id) AS recipe_id FROM shopping_item_sources GROUP BY item_id"
        ") s WHERE s.item_id = shopping_items.id"
    )
    op.drop_table("shopping_item_sources")
    op.drop_column("shopping_items", "parent_name")
    op.drop_column("ingredients", "parent_name")
