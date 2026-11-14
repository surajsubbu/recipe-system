"""merge duplicate pantry rows and make (owner, name) unique

Revision ID: d4f8b2c61a90
Revises: c7e2a9f41b3d
Create Date: 2026-10-29

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "d4f8b2c61a90"
down_revision = "c7e2a9f41b3d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, owner_id, normalized_name, quantity, unit, expires_on "
            "FROM pantry_items ORDER BY id"
        )
    ).fetchall()

    keep: dict[tuple, dict] = {}
    drop: list[int] = []
    for r in rows:
        key = (r.owner_id, r.normalized_name)
        if key not in keep:
            keep[key] = {"id": r.id, "quantity": r.quantity, "unit": r.unit, "expires_on": r.expires_on}
            continue
        k = keep[key]
        drop.append(r.id)
        if r.quantity is not None:
            if k["quantity"] is None and k["unit"] is None:
                k["quantity"], k["unit"] = r.quantity, r.unit
            elif k["unit"] == r.unit:
                k["quantity"] = (k["quantity"] or 0) + r.quantity
        if r.expires_on and (k["expires_on"] is None or r.expires_on < k["expires_on"]):
            k["expires_on"] = r.expires_on

    dup_keys = {(r.owner_id, r.normalized_name) for r in rows if r.id in set(drop)}
    for key in dup_keys:
        k = keep[key]
        conn.execute(
            sa.text("UPDATE pantry_items SET quantity=:q, unit=:u, expires_on=:e WHERE id=:id"),
            {"q": k["quantity"], "u": k["unit"], "e": k["expires_on"], "id": k["id"]},
        )
    if drop:
        conn.execute(sa.text("DELETE FROM pantry_items WHERE id = ANY(:ids)"), {"ids": drop})

    op.create_unique_constraint("uq_pantry_owner_name", "pantry_items", ["owner_id", "normalized_name"])


def downgrade() -> None:
    op.drop_constraint("uq_pantry_owner_name", "pantry_items", type_="unique")
