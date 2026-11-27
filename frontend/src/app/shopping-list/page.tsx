"use client";

import { useEffect, useState, useCallback } from "react";
import Link from "next/link";
import { useAuth } from "@clerk/nextjs";
import { shoppingApi, pantryApi } from "@/lib/api";
import type { ShoppingList, ShoppingItem } from "@/lib/types";
import { PageSpinner } from "@/components/LoadingSpinner";
import { cn, categoryMeta, capitalize } from "@/lib/utils";
import { IngredientIcon } from "@/components/IngredientIcon";
import { FamilyHeading } from "@/components/FamilyHeading";
import { PantryScanner } from "@/components/PantryScanner";
import { groupByCategory, sortedCategories, groupByFamily, amountText } from "@/lib/grouping";
import {
  TrashIcon,
  CheckIcon,
  ArchiveBoxArrowDownIcon,
  PlusIcon,
  QrCodeIcon,
} from "@heroicons/react/24/outline";

// ─── Recipe markers ───────────────────────────────────────────────────────────
// Each recipe on the list gets a letter and a colour once, in the legend at the
// top; items carry a small matching marker instead of repeating the title.

const MARKER_HUES = [152, 32, 4, 195, 280, 52];

interface RecipeRef {
  id: number;
  title: string;
  letter: string;
  hue: number;
}

function recipeLegend(items: ShoppingItem[]): Map<number, RecipeRef> {
  const legend = new Map<number, RecipeRef>();
  for (const item of items) {
    for (const src of item.sources) {
      if (legend.has(src.recipe_id)) continue;
      const n = legend.size;
      legend.set(src.recipe_id, {
        id: src.recipe_id,
        title: src.recipe_title ?? `Recipe #${src.recipe_id}`,
        // A–Z, then A2, B2… for very long lists
        letter: String.fromCharCode(65 + (n % 26)) + (n >= 26 ? Math.floor(n / 26) + 1 : ""),
        hue: MARKER_HUES[n % MARKER_HUES.length],
      });
    }
  }
  return legend;
}

function Marker({ recipe, size = "sm" }: { recipe: RecipeRef; size?: "sm" | "md" }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "flex flex-shrink-0 items-center justify-center rounded-full font-heading font-bold leading-none tabular-nums",
        size === "md" ? "h-6 w-6 text-sm" : "h-5 w-5 text-[11px]"
      )}
      style={{
        backgroundColor: `hsl(${recipe.hue} 85% 55%)`,
        color: "hsl(240 6% 5%)",
      }}
    >
      {recipe.letter}
    </span>
  );
}

export default function ShoppingListPage() {
  const { getToken } = useAuth();
  const [list, setList] = useState<ShoppingList | null>(null);
  const [loading, setLoading] = useState(true);
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addedToPantry, setAddedToPantry] = useState<Set<number>>(new Set());
  const [newItem, setNewItem] = useState("");
  const [adding, setAdding] = useState(false);
  const [scanning, setScanning] = useState(false);

  const load = useCallback(async () => {
    try {
      const token = await getToken();
      setList(await shoppingApi.get(token));
    } catch {
      setError("Failed to load shopping list.");
    } finally {
      setLoading(false);
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    load();
  }, [load]);

  async function addItem(e: React.FormEvent) {
    e.preventDefault();
    const text = newItem.trim();
    if (!text || adding) return;
    setAdding(true);
    setError(null);
    try {
      const token = await getToken();
      const item = await shoppingApi.addItem({ name: text }, token);
      if (list) {
        setList((prev) => (prev ? { ...prev, items: [...prev.items, item] } : prev));
      } else {
        await load(); // first item ever — the list was just created
      }
      setNewItem("");
    } catch (err) {
      setError(err instanceof Error ? `Couldn't add "${text}": ${err.message}` : `Couldn't add "${text}".`);
    } finally {
      setAdding(false);
    }
  }

  async function toggleItem(itemId: number, checked: boolean) {
    // Optimistic update
    setList((prev) =>
      prev
        ? {
            ...prev,
            items: prev.items.map((it) =>
              it.id === itemId ? { ...it, checked } : it
            ),
          }
        : prev
    );
    try {
      const token = await getToken();
      await shoppingApi.updateItem(itemId, { checked }, token);
    } catch {
      load(); // revert on error
    }
  }

  async function removeItem(itemId: number) {
    setList((prev) =>
      prev ? { ...prev, items: prev.items.filter((it) => it.id !== itemId) } : prev
    );
    try {
      const token = await getToken();
      await shoppingApi.removeItem(itemId, token);
    } catch {
      load();
    }
  }

  /** Reflect a scan / pantry-add locally: ticked, already in the pantry, and what was bought */
  function markBought(itemId: number, productName: string | null) {
    setList((prev) =>
      prev
        ? {
            ...prev,
            items: prev.items.map((it) =>
              it.id === itemId
                ? { ...it, checked: true, in_pantry: true, product_name: productName ?? it.product_name }
                : it
            ),
          }
        : prev
    );
  }

  async function addToPantry(item: ShoppingItem) {
    if (addedToPantry.has(item.id)) return;
    try {
      const token = await getToken();
      await pantryApi.create(
        {
          normalized_name: item.name,
          quantity: item.amount ?? undefined,
          unit: item.unit ?? undefined,
          category: item.category ?? undefined,
          shopping_item_id: item.id,
        },
        token
      );
      setAddedToPantry((prev) => new Set(prev).add(item.id));
      markBought(item.id, null);
    } catch {
      // silently ignore — button stays interactive
    }
  }

  async function clearChecked() {
    if (!confirm("Remove all checked items?")) return;
    setClearing(true);
    try {
      const token = await getToken();
      await shoppingApi.clearChecked(token);
      setList(await shoppingApi.get(token));
    } catch {
      setError("Failed to clear items.");
    } finally {
      setClearing(false);
    }
  }

  async function clearAll() {
    if (!confirm("Remove ALL items from your shopping list?")) return;
    setClearing(true);
    try {
      const token = await getToken();
      await shoppingApi.clearAll(token);
      setList((prev) => prev ? { ...prev, items: [] } : prev);
    } catch {
      setError("Failed to clear items.");
    } finally {
      setClearing(false);
    }
  }

  if (loading) return <PageSpinner />;

  const items = list?.items ?? [];
  const checkedCount = items.filter((i) => i.checked).length;
  const grouped = groupByCategory(items);
  const categories = sortedCategories(grouped);
  const legend = recipeLegend(items);

  function renderItem(item: ShoppingItem, inFamily: boolean) {
    return (
      <ItemRow
        key={item.id}
        item={item}
        inFamily={inFamily}
        legend={legend}
        inPantry={item.in_pantry || addedToPantry.has(item.id)}
        onToggle={() => toggleItem(item.id, !item.checked)}
        onPantry={() => addToPantry(item)}
        onRemove={() => removeItem(item.id)}
      />
    );
  }

  return (
    <div className="px-safe mx-auto max-w-2xl px-4 pt-6">
      {scanning && (
        <PantryScanner
          onAdded={(_item, tickedId, productName) => {
            if (tickedId !== null) markBought(tickedId, productName);
          }}
          onClose={() => setScanning(false)}
        />
      )}

      {/* Header */}
      <div className="mb-4 flex items-end justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-bold text-foreground">Shopping List</h1>
          {items.length > 0 && (
            <div className="mt-2 flex items-center gap-3">
              <div className="h-1 flex-1 overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-primary transition-[width] duration-500 ease-out"
                  style={{ width: `${(checkedCount / items.length) * 100}%` }}
                />
              </div>
              <span className="flex-shrink-0 text-xs tabular-nums text-muted-foreground">
                {checkedCount}/{items.length}
              </span>
            </div>
          )}
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => setScanning(true)}
            className="flex items-center gap-1.5 rounded-xl bg-primary px-3 py-2 text-xs font-semibold text-primary-foreground transition-transform active:scale-95"
            title="Scan products as you shop: ticks them off and adds them to the pantry"
          >
            <QrCodeIcon className="h-4 w-4" aria-hidden="true" />
            Scan
          </button>
          {items.length > 0 && (
            <>
            {checkedCount > 0 && (
              <button
                onClick={clearChecked}
                disabled={clearing}
                className="flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:border-red-500/50 hover:text-red-400 disabled:opacity-50"
              >
                <TrashIcon className="h-4 w-4" aria-hidden="true" />
                Clear checked
              </button>
            )}
            <button
              onClick={clearAll}
              disabled={clearing}
              className="flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:border-red-500/50 hover:text-red-400 disabled:opacity-50"
            >
              <TrashIcon className="h-4 w-4" aria-hidden="true" />
              Clear all
            </button>
            </>
          )}
        </div>
      </div>

      {/* Add your own item */}
      <form onSubmit={addItem} className="mb-5 flex gap-2">
        <input
          type="text"
          value={newItem}
          onChange={(e) => setNewItem(e.target.value)}
          placeholder="Add an item — e.g. 2 L milk, 500g paneer"
          aria-label="Add an item to the shopping list"
          enterKeyHint="done"
          autoComplete="off"
          className="min-w-0 flex-1 rounded-xl border border-border bg-card px-4 py-3 text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
        />
        <button
          type="submit"
          disabled={!newItem.trim() || adding}
          className="flex items-center gap-1.5 rounded-xl bg-primary px-4 text-sm font-semibold text-primary-foreground transition-opacity disabled:opacity-40"
        >
          <PlusIcon className="h-5 w-5" aria-hidden="true" />
          <span className="hidden sm:inline">Add</span>
        </button>
      </form>

      {error && (
        <p className="mb-4 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-400">
          {error}
        </p>
      )}

      {/* Which recipes this list is for — lettered once, referenced by marker below */}
      {legend.size > 0 && (
        <nav aria-label="Recipes on this list" className="mb-6">
          <h2 className="mb-2 font-heading text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">
            Shopping for
          </h2>
          <ul className="flex flex-wrap gap-2">
            {Array.from(legend.values()).map((r) => (
              <li key={r.id} className="min-w-0 max-w-full">
                <Link
                  href={`/recipe/${r.id}`}
                  className="flex min-w-0 items-center gap-2 rounded-xl border bg-card py-1.5 pl-1.5 pr-3 text-sm text-foreground transition-colors hover:bg-accent"
                  style={{ borderColor: `hsl(${r.hue} 85% 55% / 0.35)` }}
                >
                  <Marker recipe={r} size="md" />
                  <span className="truncate">{r.title}</span>
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      )}

      {/* Empty state */}
      {items.length === 0 && (
        <div className="flex flex-col items-center justify-center py-24 text-center">
          <span className="mb-3 text-5xl" role="img" aria-label="empty cart">
            🛒
          </span>
          <p className="text-lg font-semibold text-foreground">List is empty</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Type an item above, or open a recipe and tap "Add to List"
          </p>
        </div>
      )}

      {/* Grouped items */}
      <div className="space-y-6 pb-8">
        {categories.map((cat) => {
          const catItems = grouped.get(cat)!;
          const allChecked = catItems.every((i) => i.checked);
          const meta = categoryMeta(cat);

          return (
            <section key={cat ?? "other"}>
              <div className="mb-2 flex items-center gap-2">
                <span aria-hidden="true" className="text-lg">{meta.icon}</span>
                <h2
                  className={cn(
                    "text-sm font-semibold",
                    allChecked ? "text-muted-foreground line-through" : "text-foreground"
                  )}
                >
                  {meta.label}
                </h2>
                <span className="ml-auto text-xs text-muted-foreground">
                  {catItems.filter((i) => i.checked).length}/{catItems.length}
                </span>
              </div>

              <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
                {groupByFamily(catItems).map((row) =>
                  row.kind === "item" ? (
                    renderItem(row.item, false)
                  ) : (
                    <li key={`family-${row.family}`}>
                      <FamilyHeading family={row.family} icon={row.items[0].icon} />
                      <ul>{row.items.map((item) => renderItem(item, true))}</ul>
                    </li>
                  )
                )}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
  );
}

// ─── One shopping-list row ────────────────────────────────────────────────────

function ItemRow({
  item,
  inFamily,
  legend,
  inPantry,
  onToggle,
  onPantry,
  onRemove,
}: {
  item: ShoppingItem;
  inFamily: boolean;
  legend: Map<number, RecipeRef>;
  inPantry: boolean;
  onToggle: () => void;
  onPantry: () => void;
  onRemove: () => void;
}) {
  const merged = item.sources.length > 1;

  return (
    <li className={cn("flex items-center gap-1 pr-2 transition-opacity", inFamily ? "pl-4" : "pl-2", item.checked && "opacity-50")}>
      {/* Checkbox — small circle, full-size tap target */}
      <button
        onClick={onToggle}
        className="flex flex-shrink-0 items-center justify-center"
        role="checkbox"
        aria-checked={item.checked}
        aria-label={`Toggle ${item.name}`}
      >
        <span
          className={cn(
            "flex h-[22px] w-[22px] items-center justify-center rounded-full border-2 transition-colors",
            item.checked ? "border-primary bg-primary" : "border-muted-foreground/50"
          )}
        >
          {item.checked && (
            <CheckIcon className="h-3.5 w-3.5 stroke-[3] text-primary-foreground" aria-hidden="true" />
          )}
        </span>
      </button>

      {!inFamily && <IngredientIcon icon={item.icon} category={item.category} size="sm" className="mr-2" />}

      {/* Name — a lone family member shows its family above it */}
      <div className="min-w-0 flex-1 py-2.5">
        {!inFamily && item.parent_name && (
          <p className="font-heading text-[10px] font-semibold uppercase leading-tight tracking-[0.18em] text-muted-foreground">
            {item.parent_name}
          </p>
        )}
        <p className={cn("truncate text-sm text-foreground", item.checked && "line-through")}>
          {item.amount != null && (
            <span className="font-semibold tabular-nums">{amountText(item.amount, item.unit)} </span>
          )}
          {item.name}
        </p>
        {item.product_name && (
          <p className="truncate text-xs text-muted-foreground">{item.product_name}</p>
        )}
      </div>

      {/* Recipe markers — link to the recipe(s) this item is for */}
      {item.sources.length > 0 && (
        <div className="flex flex-shrink-0 items-center -space-x-1">
          {item.sources.map((src) => {
            const recipe = legend.get(src.recipe_id);
            if (!recipe) return null;
            const share = merged ? ` — ${amountText(src.amount, src.unit)}` : "";
            return (
              <Link
                key={src.recipe_id}
                href={`/recipe/${src.recipe_id}`}
                aria-label={`From ${recipe.title}${share}`}
                title={`${recipe.title}${share}${src.ingredient_name ? `\n“${capitalize(src.ingredient_name)}”` : ""}`}
                className="no-touch-min flex h-9 w-7 items-center justify-center rounded-full transition-transform hover:scale-110"
              >
                <Marker recipe={recipe} />
              </Link>
            );
          })}
        </div>
      )}

      {/* Add to pantry */}
      <button
        onClick={onPantry}
        disabled={inPantry}
        className={cn(
          "flex flex-shrink-0 items-center justify-center rounded-lg transition-colors",
          inPantry ? "text-primary" : "text-muted-foreground/70 hover:text-primary"
        )}
        aria-label={inPantry ? `${item.name} added to pantry` : `Add ${item.name} to pantry`}
        title={inPantry ? "In pantry" : "Add to pantry"}
      >
        {inPantry ? (
          <CheckIcon className="h-[18px] w-[18px]" aria-hidden="true" />
        ) : (
          <ArchiveBoxArrowDownIcon className="h-[18px] w-[18px]" aria-hidden="true" />
        )}
      </button>

      {/* Remove */}
      <button
        onClick={onRemove}
        className="flex flex-shrink-0 items-center justify-center rounded-lg text-muted-foreground/70 transition-colors hover:text-red-400"
        aria-label={`Remove ${item.name}`}
        title="Remove"
      >
        <TrashIcon className="h-[18px] w-[18px]" aria-hidden="true" />
      </button>
    </li>
  );
}
