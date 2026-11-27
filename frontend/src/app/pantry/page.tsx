"use client";

import { useEffect, useMemo, useState, useCallback } from "react";
import Link from "next/link";
import { useAuth } from "@clerk/nextjs";
import { pantryApi } from "@/lib/api";
import type { PantryItem } from "@/lib/types";
import {
  BeakerIcon,
  PlusIcon,
  TrashIcon,
  CheckIcon,
  XMarkIcon,
  MagnifyingGlassIcon,
  ShoppingCartIcon,
  ArrowDownTrayIcon,
  QrCodeIcon,
} from "@heroicons/react/24/outline";
import { cn, categoryMeta } from "@/lib/utils";
import { groupByCategory, sortedCategories, groupByFamily, amountText } from "@/lib/grouping";
import { IngredientIcon } from "@/components/IngredientIcon";
import { FamilyHeading } from "@/components/FamilyHeading";
import { PantryScanner } from "@/components/PantryScanner";
import { PageSpinner } from "@/components/LoadingSpinner";

/** Pantry rows carry `normalized_name`; the grouping helpers expect `name`. */
type Row = PantryItem & { name: string };

const SOON_DAYS = 3;

/** Whole days from today until a YYYY-MM-DD date, in local time (negative = past). */
function daysUntil(iso: string): number {
  const [y, m, d] = iso.split("-").map(Number);
  const today = new Date();
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((new Date(y, m - 1, d).getTime() - start.getTime()) / 86_400_000);
}

function expiryLabel(days: number): string {
  if (days < 0) return days === -1 ? "expired yesterday" : "expired";
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  return `in ${days} days`;
}

/** Expiring/expired items first within a category, otherwise by name. */
function byUrgency(a: Row, b: Row): number {
  const da = a.expires_on ? daysUntil(a.expires_on) : Infinity;
  const db = b.expires_on ? daysUntil(b.expires_on) : Infinity;
  const aSoon = da <= SOON_DAYS, bSoon = db <= SOON_DAYS;
  if (aSoon !== bSoon) return aSoon ? -1 : 1;
  if (aSoon && da !== db) return da - db;
  return a.name.localeCompare(b.name);
}

export default function PantryPage() {
  const { getToken } = useAuth();
  const [items, setItems] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [newItem, setNewItem] = useState("");
  const [adding, setAdding] = useState(false);
  const [query, setQuery] = useState("");
  const [scanning, setScanning] = useState(false);

  const load = useCallback(async () => {
    try {
      const token = await getToken();
      const grouped = await pantryApi.list(token);
      setItems(
        Object.values(grouped).flat().map((i) => ({ ...i, name: i.normalized_name }))
      );
    } catch {
      setError("Failed to load pantry.");
    } finally {
      setLoading(false);
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    load();
  }, [load]);

  /** Insert, or replace in place when the server merged into an existing row. */
  function upsertLocal(item: PantryItem) {
    const row: Row = { ...item, name: item.normalized_name };
    setItems((prev) =>
      prev.some((i) => i.id === row.id)
        ? prev.map((i) => (i.id === row.id ? row : i))
        : [...prev, row]
    );
  }

  async function addItem(e: React.FormEvent) {
    e.preventDefault();
    const text = newItem.trim();
    if (!text || adding) return;
    setAdding(true);
    setError(null);
    try {
      const token = await getToken();
      upsertLocal(await pantryApi.create({ normalized_name: text }, token));
      setNewItem("");
    } catch (err) {
      setError(err instanceof Error ? `Couldn't add "${text}": ${err.message}` : `Couldn't add "${text}".`);
    } finally {
      setAdding(false);
    }
  }

  async function deleteItem(item: Row) {
    setItems((prev) => prev.filter((i) => i.id !== item.id));
    try {
      const token = await getToken();
      await pantryApi.delete(item.id, token);
    } catch {
      setError(`Couldn't remove ${item.name}.`);
      load();
    }
  }

  async function clearPantry() {
    if (!confirm("Clear all pantry items?")) return;
    try {
      const token = await getToken();
      await pantryApi.clear(token);
      setItems([]);
    } catch {
      setError("Failed to clear pantry.");
    }
  }

  async function importFromShopping() {
    setImporting(true);
    setError(null);
    setNotice(null);
    try {
      const token = await getToken();
      const r = await pantryApi.importFromShoppingList(token);
      const done = r.added + r.merged;
      setNotice(
        done === 0 && r.skipped === 0 && r.tidied === 0
          ? "Nothing to import — tick items on your shopping list first."
          : `Moved ${done} item${done !== 1 ? "s" : ""} from your shopping list` +
              (r.skipped ? ` (${r.skipped} left on the list — different units).` : ".") +
              (r.tidied ? ` ${r.tidied} you'd already scanned ${r.tidied !== 1 ? "were" : "was"} just cleared off.` : "")
      );
      await load();
    } catch {
      setError("Failed to import from shopping list.");
    } finally {
      setImporting(false);
    }
  }

  const q = query.trim().toLowerCase();
  const visible = useMemo(
    () =>
      q
        ? items.filter(
            (i) =>
              i.name.includes(q) ||
              (i.parent_name ?? "").includes(q) ||
              i.products.some((p) => p.toLowerCase().includes(q))
          )
        : items,
    [items, q]
  );
  const expiringCount = items.filter(
    (i) => i.expires_on && daysUntil(i.expires_on) <= SOON_DAYS
  ).length;

  if (loading) return <PageSpinner />;

  const grouped = groupByCategory(visible);
  const categories = sortedCategories(grouped);

  return (
    <div className="px-safe mx-auto max-w-2xl px-4 pt-6">
      {scanning && <PantryScanner onAdded={(item) => upsertLocal(item)} onClose={() => setScanning(false)} />}

      {/* Header */}
      <div className="mb-4 flex items-end justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-bold text-foreground">Pantry</h1>
          <p className="mt-0.5 text-sm text-muted-foreground">
            {items.length} item{items.length !== 1 ? "s" : ""}
            {expiringCount > 0 && (
              <span className="text-warning"> · {expiringCount} expiring soon</span>
            )}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => setScanning(true)}
            className="flex items-center gap-1.5 rounded-xl bg-primary px-3 py-2 text-xs font-semibold text-primary-foreground transition-transform active:scale-95"
            title="Scan product barcodes into the pantry"
          >
            <QrCodeIcon className="h-4 w-4" aria-hidden="true" />
            Scan
          </button>
          <button
            onClick={importFromShopping}
            disabled={importing}
            className="flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:border-primary/50 hover:text-primary disabled:opacity-60"
            title="Move ticked shopping list items into the pantry"
          >
            <ArrowDownTrayIcon className="h-4 w-4" aria-hidden="true" />
            {importing ? "Importing…" : "Import"}
          </button>
          {items.length > 0 && (
            <button
              onClick={clearPantry}
              className="flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:border-red-500/50 hover:text-red-400"
            >
              <TrashIcon className="h-4 w-4" aria-hidden="true" />
              Clear all
            </button>
          )}
        </div>
      </div>

      {/* Add an item — free text, e.g. "500g paneer" */}
      <form onSubmit={addItem} className="mb-3 flex gap-2">
        <input
          type="text"
          value={newItem}
          onChange={(e) => setNewItem(e.target.value)}
          placeholder="Add an item — e.g. 2 onions, 500g paneer"
          aria-label="Add an item to the pantry"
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

      {items.length > 8 && (
        <div className="relative mb-4">
          <MagnifyingGlassIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search pantry"
            aria-label="Search pantry"
            className="w-full rounded-xl border border-border bg-card py-2 pl-9 pr-3 text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
          />
        </div>
      )}

      {error && (
        <p className="mb-4 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-400">
          {error}
        </p>
      )}
      {notice && (
        <p className="mb-4 rounded-xl border border-primary/30 bg-primary/10 p-3 text-sm text-foreground">
          {notice}
        </p>
      )}

      {/* Cook from Pantry CTA — shown when ≥3 items */}
      {items.length >= 3 && (
        <Link
          href="/pantry/cook"
          className="mb-6 flex items-center justify-between rounded-2xl border border-primary/20 bg-gradient-to-r from-primary/20 to-orange-600/10 p-4 transition-colors hover:border-primary/40"
        >
          <div>
            <p className="text-sm font-semibold text-foreground">What can I cook tonight?</p>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Based on {items.length} pantry item{items.length !== 1 ? "s" : ""}
            </p>
          </div>
          <span className="ml-4 flex-shrink-0 rounded-xl bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground">
            Find Recipes →
          </span>
        </Link>
      )}

      {/* Empty state */}
      {items.length === 0 && (
        <div className="flex flex-col items-center justify-center py-20 text-center">
          <BeakerIcon className="mb-3 h-16 w-16 text-muted-foreground/30" aria-hidden="true" />
          <p className="text-lg font-semibold text-foreground">Your pantry is empty</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Type what you have above, or move over what you've bought
          </p>
          <button
            onClick={importFromShopping}
            className="mt-4 flex items-center gap-1.5 rounded-xl border border-border bg-card px-4 py-2 text-sm font-medium text-muted-foreground"
          >
            <ShoppingCartIcon className="h-4 w-4" aria-hidden="true" />
            Import from Shopping List
          </button>
        </div>
      )}
      {items.length > 0 && visible.length === 0 && (
        <p className="py-12 text-center text-sm text-muted-foreground">
          Nothing in your pantry matches "{query}".
        </p>
      )}

      {/* Grouped items */}
      <div className="space-y-6 pb-8">
        {categories.map((cat) => {
          const catItems = grouped.get(cat)!.sort(byUrgency);
          const meta = categoryMeta(cat);
          return (
            <section key={cat ?? "other"}>
              <div className="mb-2 flex items-center gap-2">
                <span aria-hidden="true" className="text-lg">{meta.icon}</span>
                <h2 className="text-sm font-semibold text-foreground">{meta.label}</h2>
                <span className="ml-auto text-xs text-muted-foreground">{catItems.length}</span>
              </div>
              <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
                {groupByFamily(catItems).map((row) =>
                  row.kind === "item" ? (
                    <PantryRow key={row.item.id} item={row.item} inFamily={false} onDelete={deleteItem} onUpdate={upsertLocal} onError={setError} />
                  ) : (
                    <li key={`family-${row.family}`}>
                      <FamilyHeading family={row.family} icon={row.items[0].icon} />
                      <ul>
                        {row.items.map((item) => (
                          <PantryRow key={item.id} item={item} inFamily onDelete={deleteItem} onUpdate={upsertLocal} onError={setError} />
                        ))}
                      </ul>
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

// ─── One pantry row ───────────────────────────────────────────────────────────

function PantryRow({
  item,
  inFamily,
  onDelete,
  onUpdate,
  onError,
}: {
  item: Row;
  inFamily: boolean;
  onDelete: (item: Row) => void;
  onUpdate: (updated: PantryItem) => void;
  onError: (message: string) => void;
}) {
  const { getToken } = useAuth();
  const [editing, setEditing] = useState(false);
  const [qty, setQty] = useState("");
  const [unit, setUnit] = useState("");
  const [expiry, setExpiry] = useState("");
  const [saving, setSaving] = useState(false);

  const days = item.expires_on ? daysUntil(item.expires_on) : null;
  const expired = days != null && days < 0;
  const soon = days != null && days >= 0 && days <= SOON_DAYS;
  const hasAmount = item.quantity != null || !!item.unit;

  function startEdit() {
    setQty(item.quantity != null ? String(item.quantity) : "");
    setUnit(item.unit ?? "");
    setExpiry(item.expires_on ?? "");
    setEditing(true);
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      const token = await getToken();
      const parsed = qty.trim() ? parseFloat(qty) : null;
      onUpdate(
        await pantryApi.update(
          item.id,
          {
            quantity: parsed != null && !Number.isNaN(parsed) ? parsed : null,
            unit: unit.trim() || null,
            expires_on: expiry || null,
          },
          token
        )
      );
      setEditing(false);
    } catch (err) {
      onError(err instanceof Error ? `Couldn't save ${item.name}: ${err.message}` : `Couldn't save ${item.name}.`);
    } finally {
      setSaving(false);
    }
  }

  if (editing) {
    const field =
      "rounded-lg border border-border bg-muted px-2 py-1.5 text-xs text-foreground focus:border-primary focus:outline-none";
    return (
      <li className={cn("py-2 pr-2", inFamily ? "pl-4" : "pl-3")}>
        <p className="mb-1.5 flex items-center gap-2 text-sm text-foreground">
          <IngredientIcon icon={item.icon} category={item.category} size="sm" />
          <span className="capitalize">{item.name}</span>
        </p>
        <form onSubmit={save} className="flex flex-wrap items-center gap-2">
          <input type="number" value={qty} onChange={(e) => setQty(e.target.value)} placeholder="Qty" aria-label="Quantity" min="0" step="any" autoFocus className={cn(field, "w-20")} />
          <input type="text" value={unit} onChange={(e) => setUnit(e.target.value)} placeholder="unit" aria-label="Unit" className={cn(field, "w-20")} />
          <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} aria-label="Expiry date" className={field} />
          <button type="submit" disabled={saving} aria-label="Save" className="flex items-center rounded-lg bg-primary p-1.5 text-primary-foreground disabled:opacity-60">
            <CheckIcon className="h-4 w-4" aria-hidden="true" />
          </button>
          <button type="button" onClick={() => setEditing(false)} aria-label="Cancel" className="flex items-center rounded-lg border border-border p-1.5 text-muted-foreground">
            <XMarkIcon className="h-4 w-4" aria-hidden="true" />
          </button>
        </form>
      </li>
    );
  }

  return (
    <li className={cn("flex items-center gap-1 pr-2", inFamily ? "pl-4" : "pl-3", expired && "bg-red-500/5")}>
      {!inFamily && <IngredientIcon icon={item.icon} category={item.category} size="sm" className="mr-2" />}

      {/* Name — tap to edit amount / expiry */}
      <button onClick={startEdit} className="min-w-0 flex-1 py-2.5 text-left" title="Edit amount and expiry">
        {!inFamily && item.parent_name && (
          <p className="font-heading text-[10px] font-semibold uppercase leading-tight tracking-[0.18em] text-muted-foreground">
            {item.parent_name}
          </p>
        )}
        <p className="truncate text-sm capitalize text-foreground">
          {hasAmount && (
            <span className="font-semibold tabular-nums normal-case">{amountText(item.quantity, item.unit)} </span>
          )}
          {item.name}
        </p>
        {item.products.length > 0 && (
          <p className="truncate text-xs text-muted-foreground">{item.products.join(", ")}</p>
        )}
      </button>

      {days != null && (
        <span
          className={cn(
            "flex-shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium",
            expired
              ? "bg-red-500/15 text-red-400"
              : soon
                ? "bg-warning/15 text-warning"
                : "text-muted-foreground"
          )}
          title={`Expires ${item.expires_on}`}
        >
          {expiryLabel(days)}
        </span>
      )}

      <button
        onClick={() => onDelete(item)}
        className="flex flex-shrink-0 items-center justify-center rounded-lg text-muted-foreground/70 transition-colors hover:text-red-400"
        aria-label={`Remove ${item.name} from pantry`}
        title="Remove"
      >
        <TrashIcon className="h-[18px] w-[18px]" aria-hidden="true" />
      </button>
    </li>
  );
}
