"""
/pantry  — user's pantry inventory (CRUD + shopping-list import).

Permissions: all endpoints scoped to current_user.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.auth import get_current_user
from app.database import get_db
from app.models import BarcodeProduct, PantryItem, ShoppingItem, ShoppingList, User
from app.schemas import (
    BarcodeLookup,
    PantryBulkCreate,
    PantryBulkEntry,
    PantryBulkResult,
    PantryImportResult,
    PantryItemCreate,
    PantryItemOut,
    PantryItemUpdate,
    ReceiptLine,
    ReceiptParse,
    ShoppingMatch,
)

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


async def _tick_shopping_item(db, owner_id: int, item_id: int, label: Optional[str]) -> bool:
    """Mark a shopping-list item as bought and already in the pantry (so Import won't add it again)."""
    row = (
        await db.execute(
            select(ShoppingItem)
            .join(ShoppingList, ShoppingItem.list_id == ShoppingList.id)
            .where(ShoppingItem.id == item_id, ShoppingList.owner_id == owner_id)
        )
    ).scalars().first()
    if not row:
        return False    # stale id (item removed meanwhile): the pantry add still stands
    row.checked = True
    row.in_pantry = True
    if label:
        row.product_name = label
    return True


async def _upsert_pantry_item(
    db: AsyncSession, owner_id: int, data: PantryItemCreate
) -> tuple[PantryItem, bool, bool]:
    """
    Add an item, or merge it into the existing row of the same name. Shared by the
    single, bulk and receipt flows so they behave identically: canonical name and
    category, remembered barcode, product names, shopping-list tick.
    Returns (row, merged_into_existing, ticked_a_shopping_item).
    """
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
        await _remember_barcode(db, owner_id, data.barcode, name, label, quantity, unit, category)

    # Autoflush makes a row added earlier in the same request visible here
    existing = (
        await db.execute(
            select(PantryItem).where(
                PantryItem.owner_id == owner_id,
                PantryItem.normalized_name == name,
            )
        )
    ).scalars().first()
    if existing:
        _merge_into(existing, quantity, unit, data.expires_on)
        _add_product(existing, label)
        # The column has no onupdate; set it so "added in the last day" checks see merges too
        existing.updated_at = datetime.now(timezone.utc)
        item, merged = existing, True
    else:
        item = PantryItem(
            owner_id=owner_id,
            normalized_name=name,
            quantity=quantity,
            unit=unit,
            category=category,
            expires_on=data.expires_on,
        )
        _add_product(item, label)
        db.add(item)
        merged = False

    ticked = False
    if data.shopping_item_id is not None:
        ticked = await _tick_shopping_item(db, owner_id, data.shopping_item_id, label)

    await db.flush()
    return item, merged, ticked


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
    if category is None and name:
        # Not in the dictionary. Open Food Facts names in Germany are German ("Bio Vollmilch"),
        # so ask the normalizer once for the English generic name; it is remembered per barcode.
        from app.agents.normalizer_agent import normalize_ingredients  # noqa: PLC0415
        norm = (await run_in_threadpool(normalize_ingredients, [name]))[0]
        name, category = (norm.normalized_name or name)[:500], norm.category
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
    item, _merged, _ticked = await _upsert_pantry_item(db, current_user.id, data)
    return PantryItemOut.model_validate(item)


# ─── POST /pantry/items/bulk ──────────────────────────────────────────────────

@router.post("/items/bulk", response_model=PantryBulkResult, status_code=status.HTTP_201_CREATED)
async def add_pantry_items_bulk(
    data: PantryBulkCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add several items in one transaction (e.g. a reviewed receipt); each is merged exactly like a single add."""
    entries: List[PantryBulkEntry] = []
    added = merged = ticked = 0
    for payload in data.items:
        item, was_merged, was_ticked = await _upsert_pantry_item(db, current_user.id, payload)
        added += 0 if was_merged else 1
        merged += 1 if was_merged else 0
        ticked += 1 if was_ticked else 0
        label = (payload.product_name or "").strip()[:200] or None
        entries.append(PantryBulkEntry(
            item=PantryItemOut.model_validate(item),
            merged=was_merged,
            ticked_shopping_item_id=payload.shopping_item_id if was_ticked else None,
            product_name=label,
        ))
    return PantryBulkResult(entries=entries, added=added, merged=merged, ticked=ticked)


# ─── POST /pantry/receipt ─────────────────────────────────────────────────────

MAX_RECEIPT_PHOTOS = 3
MAX_RECEIPT_BYTES = 8 * 1024 * 1024
RECENT = timedelta(hours=24)


def _sniff_image(data: bytes) -> Optional[str]:
    """Image type from the file's own bytes (the client's content-type is not trusted)."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.post("/receipt", response_model=ReceiptParse)
async def read_receipt_photos(
    files: List[UploadFile] = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Turn 1–3 photos of a grocery receipt into a list of pantry items to review.
    Nothing is saved or stored: the photos go to the vision model and are dropped.
    """
    from app.agents.normalizer_agent import normalize_ingredients  # noqa: PLC0415
    from app.agents.receipt_agent import ReceiptError, quantity_for, read_receipt  # noqa: PLC0415
    from app.services.ingredients import estimate_shelf_life  # noqa: PLC0415
    from app.services.shopping_match import load_list_items, rank_matches  # noqa: PLC0415

    if not 1 <= len(files) <= MAX_RECEIPT_PHOTOS:
        raise HTTPException(status_code=422, detail=f"Send 1 to {MAX_RECEIPT_PHOTOS} photos of the receipt.")

    images: list[tuple[bytes, str]] = []
    for f in files:
        data = await f.read(MAX_RECEIPT_BYTES + 1)
        if len(data) > MAX_RECEIPT_BYTES:
            raise HTTPException(status_code=413, detail="That photo is too large (the limit is 8 MB).")
        mime = _sniff_image(data)
        if not mime:
            raise HTTPException(status_code=422, detail="Please send photos as JPEG, PNG or WebP.")
        images.append((data, mime))

    try:
        parsed = await run_in_threadpool(read_receipt, images)
    except ReceiptError as exc:
        raise HTTPException(status_code=502 if exc.retryable else 422, detail=str(exc)) from exc
    if not parsed.lines:
        raise HTTPException(
            status_code=422,
            detail="I couldn't find any food items on that receipt. Try a sharper photo of the whole receipt.",
        )

    normalized = await run_in_threadpool(normalize_ingredients, [line.name for line in parsed.lines])

    purchase = parsed.purchase_date or date.today()
    cutoff = datetime.now(timezone.utc) - RECENT
    pantry_rows = (
        await db.execute(select(PantryItem).where(PantryItem.owner_id == current_user.id))
    ).scalars().all()
    recent_names = {p.normalized_name for p in pantry_rows if p.updated_at and p.updated_at >= cutoff}
    list_items = await load_list_items(db, current_user.id)

    lines: List[ReceiptLine] = []
    for raw, norm in zip(parsed.lines, normalized):
        name = (norm.normalized_name or raw.name).strip().lower()[:500]
        quantity, unit = quantity_for(raw)
        days = estimate_shelf_life(name, norm.category)
        lines.append(ReceiptLine(
            text=raw.text,
            product_name=raw.product,
            name=name,
            parent_name=norm.parent,
            category=norm.category,
            quantity=quantity,
            unit=unit,
            shelf_life_days=days,
            suggested_expiry=purchase + timedelta(days=days) if days else None,
            shopping_matches=[
                ShoppingMatch(id=i.id, name=i.name, amount=i.amount, unit=i.unit)
                for i in rank_matches(list_items.open, name)
            ],
            possible_duplicate=name in recent_names or bool(rank_matches(list_items.in_pantry, name, 1)),
        ))
    return ReceiptParse(
        store=parsed.store,
        purchase_date=purchase,
        date_from_receipt=parsed.purchase_date is not None,
        lines=lines,
    )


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
