"""
/shopping-list  — manage a user's active shopping list.

GET  /shopping-list                     → user's current list (created on demand)
POST /shopping-list/items               → add a manual item
POST /shopping-list/generate/{recipe_id}→ bulk-add recipe ingredients
PATCH /shopping-list/items/{item_id}    → update / check / uncheck an item
DELETE /shopping-list/items/{item_id}   → remove one item
DELETE /shopping-list/clear-checked     → remove all checked items

One active list per user — we always operate on the most recent one and
create it automatically if it doesn't exist. Every item remembers which
recipes asked for it (ShoppingItem.sources), including after merging.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import assert_can_view_recipe, get_current_user
from app.database import get_db
from app.models import Recipe, ShoppingItem, ShoppingItemSource, ShoppingList, User
from app.schemas import (
    ShoppingItemCreate,
    ShoppingItemOut,
    ShoppingItemUpdate,
    ShoppingListOut,
)

router = APIRouter()


# ─── Pluralization helper ──────────────────────────────────────────────────────

def _singularize(name: str) -> str:
    """Strip common English plural suffixes to normalize ingredient names for merging."""
    lower = name.lower().strip()
    if lower.endswith("ies") and len(lower) > 4:
        return lower[:-3] + "y"  # berries -> berry
    if lower.endswith("ves") and len(lower) > 4:
        return lower[:-3] + "f"  # halves -> half
    if lower.endswith("ses") or lower.endswith("ches") or lower.endswith("shes") or lower.endswith("xes") or lower.endswith("zes"):
        return lower[:-2]  # tomatoes stays, but addresses -> address, etc.
    if lower.endswith("oes") and len(lower) > 4:
        return lower[:-2]  # tomatoes -> tomato, potatoes -> potato
    if lower.endswith("s") and not lower.endswith("ss") and len(lower) > 3:
        return lower[:-1]  # onions -> onion
    return lower


# ─── Helper: get-or-create the user's active shopping list ───────────────────

# Items with their sources and source recipes, so nothing lazy-loads in async
_ITEM_SOURCES = selectinload(ShoppingItem.sources).selectinload(ShoppingItemSource.recipe)


async def get_or_create_list(user: User, db: AsyncSession) -> ShoppingList:
    result = await db.execute(
        select(ShoppingList)
        .where(ShoppingList.owner_id == user.id)
        .options(selectinload(ShoppingList.items).options(_ITEM_SOURCES))
        .order_by(ShoppingList.created_at.desc())
        .limit(1)
    )
    shopping_list = result.scalar_one_or_none()
    if not shopping_list:
        shopping_list = ShoppingList(owner_id=user.id, items=[])
        db.add(shopping_list)
        await db.flush()
    return shopping_list


def add_recipe_to_list(shopping_list: ShoppingList, recipe: Recipe, ingredients) -> None:
    """
    Merge a recipe's ingredients into the list. Items merge on singular name
    + unit (feta and cheddar stay separate), and each one records how much
    this recipe wants, so the list can show where every item came from.
    The list's items must be loaded with their sources (get_or_create_list).
    """
    by_key: dict[tuple, ShoppingItem] = {
        (_singularize(it.name), (it.unit or "").lower()): it for it in shopping_list.items
    }
    for ing in ingredients:
        name = ing.normalized_name or ing.name
        key = (_singularize(name), (ing.unit or "").lower())
        item = by_key.get(key)
        if item is None:
            item = ShoppingItem(
                name=name[:500],
                parent_name=ing.parent_name,
                amount=ing.amount,
                unit=ing.unit,
                category=ing.category or "other",
                checked=False,
                sources=[],
            )
            shopping_list.items.append(item)
            by_key[key] = item
        else:
            # Merge amounts when both are numeric; otherwise leave as-is
            if item.amount is not None and ing.amount is not None:
                item.amount = round(item.amount + ing.amount, 4)
            item.parent_name = item.parent_name or ing.parent_name

        source = next((s for s in item.sources if s.recipe_id == recipe.id), None)
        if source is None:
            item.sources.append(ShoppingItemSource(
                recipe_id=recipe.id,
                recipe=recipe,
                amount=ing.amount,
                unit=ing.unit,
                ingredient_name=ing.name[:500],
            ))
        elif source.amount is not None and ing.amount is not None:
            source.amount = round(source.amount + ing.amount, 4)


async def _get_item_or_404(item_id: int, user: User, db: AsyncSession) -> ShoppingItem:
    result = await db.execute(
        select(ShoppingItem)
        .join(ShoppingList)
        .where(ShoppingItem.id == item_id, ShoppingList.owner_id == user.id)
        .options(_ITEM_SOURCES)
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Shopping item not found")
    return item


# ─── GET /shopping-list ───────────────────────────────────────────────────────

@router.get("", response_model=ShoppingListOut)
async def get_shopping_list(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return (or auto-create) the user's active shopping list."""
    return await get_or_create_list(current_user, db)


# ─── POST /shopping-list/items ────────────────────────────────────────────────

@router.post(
    "/items",
    response_model=ShoppingItemOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_item(
    data: ShoppingItemCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Manually add a single item to the shopping list.

    `name` may be a free-text line like "2 cups milk" or "500g paneer": the
    amount and unit are split off (unless sent separately), and the item is
    matched against the ingredient dictionary for its canonical name and
    category. Non-food items ("toilet paper") land in "other".
    """
    from app.agents.normalizer_agent import _keyword_categorize  # noqa: PLC0415
    from app.services.ingredients import resolve, valid_category  # noqa: PLC0415
    from app.utils.text import canonical_unit, parse_item_line  # noqa: PLC0415

    name, amount, unit = data.name.strip(), data.amount, canonical_unit(data.unit)
    if amount is None and unit is None:
        name, amount, unit = parse_item_line(name)
    if not name:
        raise HTTPException(status_code=422, detail="Item name is required")

    info = resolve(name)
    if info:
        name = info.name
    category = data.category and valid_category(data.category)
    if not category or category == "other":
        category = info.category if info else _keyword_categorize(name)

    shopping_list = await get_or_create_list(current_user, db)
    item = ShoppingItem(
        list_id=shopping_list.id,
        name=name[:500],
        parent_name=info.parent if info else None,
        amount=amount,
        unit=unit,
        category=category,
        checked=False,
        sources=[],   # typed in by the user, not from a recipe
    )
    db.add(item)
    await db.flush()
    return item


# ─── POST /shopping-list/generate/{recipe_id} ────────────────────────────────

@router.post(
    "/generate/{recipe_id}",
    response_model=ShoppingListOut,
    status_code=status.HTTP_201_CREATED,
)
async def generate_from_recipe(
    recipe_id: int,
    exclude_ids: list[int] = Query(default=[]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Bulk-add all ingredients from a recipe to the shopping list.
    Uses the normalized name, family and category from ingestion.
    """
    result = await db.execute(
        select(Recipe)
        .where(Recipe.id == recipe_id)
        .options(selectinload(Recipe.ingredients))
    )
    recipe = result.scalar_one_or_none()
    assert_can_view_recipe(recipe, current_user)

    shopping_list = await get_or_create_list(current_user, db)
    exclude_set = set(exclude_ids)
    add_recipe_to_list(
        shopping_list, recipe, [ing for ing in recipe.ingredients if ing.id not in exclude_set]
    )
    await db.flush()
    return shopping_list


# ─── PATCH /shopping-list/items/{item_id} ─────────────────────────────────────

@router.patch("/items/{item_id}", response_model=ShoppingItemOut)
async def update_item(
    item_id: int,
    data: ShoppingItemUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Check/uncheck an item, or update its details."""
    item = await _get_item_or_404(item_id, current_user, db)

    if data.checked is not None:
        item.checked = data.checked
    if data.name is not None:
        from app.services.ingredients import resolve  # noqa: PLC0415
        item.name = data.name
        info = resolve(data.name)
        item.parent_name = info.parent if info else None
    if data.amount is not None:
        item.amount = data.amount
    if data.unit is not None:
        item.unit = data.unit
    if data.category is not None:
        item.category = data.category

    await db.flush()
    return item


# ─── DELETE /shopping-list/items/{item_id} ────────────────────────────────────

@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    item = await _get_item_or_404(item_id, current_user, db)
    await db.delete(item)


# ─── DELETE /shopping-list/clear-checked ─────────────────────────────────────

@router.delete("/clear-checked", status_code=status.HTTP_204_NO_CONTENT)
async def clear_checked_items(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove all checked items from the user's active list."""
    shopping_list = await get_or_create_list(current_user, db)
    for item in list(shopping_list.items):
        if item.checked:
            await db.delete(item)


# ─── DELETE /shopping-list/clear ─────────────────────────────────────────────

@router.delete("/clear", status_code=status.HTTP_204_NO_CONTENT)
async def clear_all_items(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Remove all items from the user's active shopping list."""
    shopping_list = await get_or_create_list(current_user, db)
    for item in list(shopping_list.items):
        await db.delete(item)
