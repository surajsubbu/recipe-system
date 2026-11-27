"""
Which unticked shopping-list item does a scanned product satisfy?

A scan of "Heinz Tomato Ketchup" (pantry name "ketchup") should tick a list
item "ketchup"; a scan of "cheddar" should tick "cheese". A generic scan
("cheese") must NOT tick a specific item ("feta"), that guess is too loose.
"""
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ShoppingItem, ShoppingList
from app.services.ingredients import resolve


def _canon(name: str) -> tuple[str, Optional[str], bool]:
    """(canonical name, family, known to the dictionary)"""
    n = name.lower().strip()
    info = resolve(n)
    return (info.name, info.parent, True) if info else (n, None, False)


def match_tier(scanned: str, scanned_parent: Optional[str], scanned_known: bool, item_name: str) -> Optional[int]:
    """
    0 = same ingredient; 1 = a name the dictionary doesn't know that ends with the
    list item ("chocolate chip cookie" → "cookie"), never for known ingredients, so
    "coconut milk" does not tick "milk"; 2 = the list item is the scan's family
    ("cheddar" → "cheese").
    """
    item, _, _ = _canon(item_name)
    if item == scanned:
        return 0
    if not scanned_known and scanned.endswith(f" {item}"):
        return 1
    if scanned_parent and item == scanned_parent:
        return 2
    return None


@dataclass
class ListItems:
    """The user's current shopping list, split by what a scan could still do with each item."""
    open: list[ShoppingItem] = field(default_factory=list)         # not ticked: a scan can tick these
    in_pantry: list[ShoppingItem] = field(default_factory=list)    # already scanned in the shop


async def load_list_items(db: AsyncSession, owner_id: int) -> ListItems:
    """One query pair for the whole list, so a receipt with 40 lines does not query 80 times."""
    shopping_list = (
        await db.execute(
            select(ShoppingList)
            .where(ShoppingList.owner_id == owner_id)
            .order_by(ShoppingList.created_at.desc())
            .limit(1)
        )
    ).scalars().first()
    if not shopping_list:
        return ListItems()

    items = (
        await db.execute(select(ShoppingItem).where(ShoppingItem.list_id == shopping_list.id))
    ).scalars().all()
    return ListItems(
        open=[i for i in items if not i.checked and not i.in_pantry],
        in_pantry=[i for i in items if i.in_pantry],
    )


def rank_matches(items: list[ShoppingItem], name: str, limit: int = 3) -> list[ShoppingItem]:
    """Best-first items from `items` that a product called `name` could cover."""
    scanned, parent, known = _canon(name)
    ranked = []
    for item in items:
        tier = match_tier(scanned, parent, known, item.name)
        if tier is not None:
            ranked.append((tier, item.id, item))
    ranked.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in ranked[:limit]]


async def find_shopping_matches(
    db: AsyncSession,
    owner_id: int,
    name: str,
    limit: int = 3,
) -> list[ShoppingItem]:
    """Best-first unticked items on the user's current list that this product could cover."""
    return rank_matches((await load_list_items(db, owner_id)).open, name, limit)
