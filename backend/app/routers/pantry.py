"""
/pantry  — user's pantry inventory (CRUD + shopping-list import).

Permissions: all endpoints scoped to current_user.
"""
from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import BarcodeProduct, PantryItem, ShoppingItem, ShoppingList, User
from app.schemas import BarcodeLookup, PantryImportResult, ShoppingMatch, PantryItemCreate, PantryItemOut, PantryItemUpdate

router = APIRouter()


# ─── GET /pantry ──────────────────────────────────────────────────────────────

@router.get("", response_model=Dict[str, List[PantryItemOut]])
async def get_pantry(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return all pantry items grouped by category."""
    result = await db.execute(
        select(PantryItem)
        .where(PantryItem.owner_id == current_user.id)
        .order_by(PantryItem.category.nullslast(), PantryItem.normalized_name)
    )
    items = result.scalars().all()

    grouped: Dict[str, List[PantryItemOut]] = {}
    for item in items:
        cat = item.category or "other"
        grouped.setdefault(cat, []).append(PantryItemOut.model_validate(item))
    return grouped


# ─── Helpers ──────────────────────────────────────────────────────────────────

MAX_PRODUCTS = 5


def _add_product(item: PantryItem, label: Optional[str]) -> None:
    """Remember the product names behind a pantry row ("Heinz Tomato Ketchup"), without repeats."""
    if not label:
        return
    names = list(item.products or [])
    if label.lower() not in (n.lower() for n in names):
        names.append(label)
    item.products = names[-MAX_PRODUCTS:]      # new list, so the JSON change is saved

def _merge_into(existing: PantryItem, quantity, unit, expires_on) -> bool:
    """
    Fold an incoming amount into an existing row. Quantities only add up when
    the units agree; returns False when they don't (the row is left as is).
    """
    if quantity is not None:
        if existing.quantity is None and existing.unit is None:
            existing.quantity, existing.unit = quantity, unit
        elif existing.unit == unit:
            existing.quantity = (existing.quantity or 0) + quantity
        else:
            return False
    if expires_on and (existing.expires_on is None or expires_on < existing.expires_on):
        existing.expires_on = expires_on
    return True


async def _remember_barcode(db, owner_id, barcode, name, product_name, quantity, unit, category) -> None:
    """Keep the name/pack size the user confirmed, so scanning it again is instant."""
    row = (
        await db.execute(
            select(BarcodeProduct).where(
                BarcodeProduct.owner_id == owner_id,
                BarcodeProduct.barcode == barcode,
            )
        )
    ).scalars().first()
    if row:
        row.name, row.quantity, row.unit, row.category = name, quantity, unit, category
        if product_name:
            row.product_name = product_name
    else:
        db.add(BarcodeProduct(
            owner_id=owner_id, barcode=barcode, name=name, product_name=product_name,
            quantity=quantity, unit=unit, category=category,
        ))


async def _tick_shopping_item(db, owner_id: int, item_id: int, label: Optional[str]) -> None:
    """Mark a shopping-list item as bought and already in the pantry (so Import won't add it again)."""
    row = (
        await db.execute(
            select(ShoppingItem)
            .join(ShoppingList, ShoppingItem.list_id == ShoppingList.id)
            .where(ShoppingItem.id == item_id, ShoppingList.owner_id == owner_id)
        )
    ).scalars().first()
    if not row:
        return          # stale id (item removed meanwhile): the pantry add still stands
    row.checked = True
    row.in_pantry = True
    if label:
        row.product_name = label


# ─── GET /pantry/barcode/{code} ───────────────────────────────────────────────

@router.get("/barcode/{code}", response_model=BarcodeLookup)
async def lookup_barcode(
    code: str = Path(..., pattern=r"^\d{6,14}$"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Details for a scanned barcode: the user's own remembered entry first, then
    Open Food Facts. Always answers 200 — `found: false` means the user types
    the name. The expiry is only an estimate for the user to confirm or edit.
    """
    from app.agents.normalizer_agent import _keyword_categorize  # noqa: PLC0415
    from app.services.barcode import best_brand, lookup_off, parse_pack_size, pick_name, product_label  # noqa: PLC0415
    from app.services.ingredients import estimate_shelf_life, valid_category  # noqa: PLC0415
    from app.services.shopping_match import find_shopping_matches  # noqa: PLC0415

    async def matches_for(name: str) -> list[ShoppingMatch]:
        found = await find_shopping_matches(db, current_user.id, name)
        return [ShoppingMatch(id=i.id, name=i.name, amount=i.amount, unit=i.unit) for i in found]

    def with_shelf_life(out: dict, tags: tuple[str, ...] = ()) -> BarcodeLookup:
        days = estimate_shelf_life(out.get("name"), out.get("category"), tags)
        out["shelf_life_days"] = days
        out["suggested_expiry"] = date.today() + timedelta(days=days) if days else None
        return BarcodeLookup(barcode=code, **out)

    remembered = (
        await db.execute(
            select(BarcodeProduct).where(
                BarcodeProduct.owner_id == current_user.id,
                BarcodeProduct.barcode == code,
            )
        )
    ).scalars().first()
    if remembered:
        return with_shelf_life({
            "found": True, "source": "remembered", "name": remembered.name,
            "product_name": remembered.product_name,
            "shopping_matches": await matches_for(remembered.name),
            "quantity": remembered.quantity, "unit": remembered.unit,
            "category": remembered.category,
        })

    product = await lookup_off(code)
    if not product:
        return BarcodeLookup(barcode=code, found=False, source="none")

    name, category = pick_name(product)
    category = valid_category(category) if category else _keyword_categorize(name)
    quantity, unit = parse_pack_size(product.get("quantity"))
    brand = best_brand(product.get("brands")) or None
    return with_shelf_life(
        {
            "found": True, "source": "openfoodfacts", "name": name, "brand": brand,
            "product_name": product_label(product),
            "shopping_matches": await matches_for(name),
            "quantity": quantity, "unit": unit, "category": category,
        },
        tuple(product.get("categories_tags") or ()),
    )


# ─── POST /pantry/items ───────────────────────────────────────────────────────

@router.post("/items", response_model=PantryItemOut, status_code=status.HTTP_201_CREATED)
async def add_pantry_item(
    data: PantryItemCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add an item, or merge into the existing row if it's already in the pantry."""
    from app.agents.normalizer_agent import _keyword_categorize  # noqa: PLC0415
    from app.services.ingredients import resolve, valid_category  # noqa: PLC0415
    from app.utils.text import canonical_unit, parse_item_line  # noqa: PLC0415

    name, quantity, unit = data.normalized_name.strip().lower(), data.quantity, canonical_unit(data.unit)
    if quantity is None and unit is None:
        name, quantity, unit = parse_item_line(name)
    name = name.strip().lower()
    if not name:
        raise HTTPException(status_code=422, detail="Item name is required")

    # Canonical name ("jeera" → "cumin seeds") so pantry matching finds recipes;
    # specific names stay specific ("feta" doesn't become "cheese")
    info = resolve(name)
    if info:
        name = info.name
    name = name[:500]
    category = data.category and valid_category(data.category)
    # If no category provided or it's "other", use the dictionary / keyword rules
    if not category or category == "other":
        category = info.category if info else _keyword_categorize(name)

    label = (data.product_name or "").strip()[:200] or None
    if data.barcode:
        await _remember_barcode(db, current_user.id, data.barcode, name, label, quantity, unit, category)

    existing = (
        await db.execute(
            select(PantryItem).where(
                PantryItem.owner_id == current_user.id,
                PantryItem.normalized_name == name,
            )
        )
    ).scalars().first()
    if existing:
        _merge_into(existing, quantity, unit, data.expires_on)
        _add_product(existing, label)
        item = existing
    else:
        item = PantryItem(
            owner_id=current_user.id,
            normalized_name=name,
            quantity=quantity,
            unit=unit,
            category=category,
            expires_on=data.expires_on,
        )
        _add_product(item, label)
        db.add(item)

    if data.shopping_item_id is not None:
        await _tick_shopping_item(db, current_user.id, data.shopping_item_id, label)

    await db.flush()
    return PantryItemOut.model_validate(item)


# ─── PATCH /pantry/items/{id} ─────────────────────────────────────────────────

@router.patch("/items/{item_id}", response_model=PantryItemOut)
async def update_pantry_item(
    item_id: int,
    data: PantryItemUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.utils.text import canonical_unit  # noqa: PLC0415

    result = await db.execute(
        select(PantryItem).where(
            PantryItem.id == item_id,
            PantryItem.owner_id == current_user.id,
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Pantry item not found")

    # Fields the client sent explicitly — including null, which clears them
    for field in data.model_fields_set:
        value = getattr(data, field)
        if field == "unit":
            value = canonical_unit(value)
        if field == "category" and value is None:
            continue    # category can't be blank
        setattr(item, field, value)

    await db.flush()
    return PantryItemOut.model_validate(item)


# ─── DELETE /pantry/items/{id} ────────────────────────────────────────────────

@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pantry_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(PantryItem).where(
            PantryItem.id == item_id,
            PantryItem.owner_id == current_user.id,
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Pantry item not found")
    await db.delete(item)


# ─── DELETE /pantry/clear ─────────────────────────────────────────────────────

@router.delete("/clear", status_code=status.HTTP_204_NO_CONTENT)
async def clear_pantry(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await db.execute(delete(PantryItem).where(PantryItem.owner_id == current_user.id))


# ─── POST /pantry/import-shopping-list ───────────────────────────────────────

@router.post("/import-shopping-list", response_model=PantryImportResult)
async def import_from_shopping_list(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Move checked shopping-list items into the pantry. Names are resolved to the
    canonical ingredient so "Onions" lands on the existing "onion" row, and
    imported items are removed from the list so a second click adds nothing.
    """
    from app.services.ingredients import resolve  # noqa: PLC0415

    sl_result = await db.execute(
        select(ShoppingList).where(ShoppingList.owner_id == current_user.id)
    )
    shopping_list = sl_result.scalars().first()
    empty = PantryImportResult(added=0, merged=0, skipped=0, tidied=0, items=[])
    if not shopping_list:
        return empty

    items_result = await db.execute(
        select(ShoppingItem).where(
            ShoppingItem.list_id == shopping_list.id,
            ShoppingItem.checked == True,  # noqa: E712
        )
    )
    checked_items = items_result.scalars().all()
    if not checked_items:
        return empty

    pantry_rows = (
        await db.execute(select(PantryItem).where(PantryItem.owner_id == current_user.id))
    ).scalars().all()
    by_name = {p.normalized_name: p for p in pantry_rows}

    added = merged = skipped = tidied = 0
    touched: dict[int, PantryItem] = {}
    for si in checked_items:
        if si.in_pantry:                 # scanned in the shop: already counted, just tidy it off the list
            await db.delete(si)
            tidied += 1
            continue
        name = (si.name or "").strip().lower()
        if not name:
            skipped += 1
            continue
        info = resolve(name)
        if info:
            name = info.name
        name = name[:500]

        row = by_name.get(name)
        if row:
            if _merge_into(row, si.amount, si.unit, None):
                merged += 1
            else:
                skipped += 1        # different unit — leave the shopping item in place
                continue
        else:
            row = PantryItem(
                owner_id=current_user.id,
                normalized_name=name,
                quantity=si.amount,
                unit=si.unit,
                category=si.category,
            )
            db.add(row)
            by_name[name] = row
            added += 1
        touched[id(row)] = row
        await db.delete(si)

    await db.flush()
    return PantryImportResult(
        added=added,
        merged=merged,
        skipped=skipped,
        tidied=tidied,
        items=[PantryItemOut.model_validate(r) for r in touched.values()],
    )
