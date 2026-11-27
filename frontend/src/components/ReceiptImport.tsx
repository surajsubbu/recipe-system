"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { CameraIcon, CheckIcon, EyeSlashIcon, LockClosedIcon, PhotoIcon, XMarkIcon } from "@heroicons/react/24/outline";
import { pantryApi } from "@/lib/api";
import { amountText } from "@/lib/grouping";
import { coverBands, downscaleImage, type CoverBand } from "@/lib/image";
import type {
  PantryBulkResult,
  PantryItem,
  PantryItemCreate,
  ReceiptLine,
  ReceiptParse,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { IngredientIcon } from "@/components/IngredientIcon";
import { ReceiptCoverEditor } from "@/components/ReceiptCoverEditor";

const MAX_PHOTOS = 3;
const READ_TIMEOUT_MS = 100_000; // the server gives up at ~75 s; this only covers a dead connection

const field =
  "w-full rounded-xl border border-border bg-muted px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none";
const sectionLabel =
  "font-heading text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground";

type Stage = "capture" | "reading" | "review" | "done";

interface Photo {
  id: number;
  /** The downscaled photo as taken, kept so the cover can be edited again */
  source: File;
  bands: CoverBand[];
  /** What is uploaded: `source` with the bands blacked out */
  file: File;
  /** Preview of `file` */
  url: string;
}

/** One receipt line in the review, with whatever the user has edited so far */
interface Row {
  line: ReceiptLine;
  selected: boolean;
  name: string;
  nameEdited: boolean;
  qty: string;
  unit: string;
  expiry: string;
  /** Tick the best-matching shopping-list item */
  tick: boolean;
}

function toRow(line: ReceiptLine): Row {
  return {
    line,
    selected: !line.possible_duplicate,
    name: line.name,
    nameEdited: false,
    qty: line.quantity != null ? String(line.quantity) : "",
    unit: line.unit ?? "",
    expiry: line.suggested_expiry ?? "",
    tick: line.shopping_matches.length > 0,
  };
}

function errorText(err: unknown): string {
  if (err instanceof DOMException && err.name === "AbortError") {
    return "That took too long. Check your connection and try again.";
  }
  if (err instanceof TypeError) return "Couldn't reach the server. Check your connection and try again.";
  return err instanceof Error ? err.message : "Couldn't read the receipt.";
}

function longDate(iso: string): string {
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/**
 * Full-screen receipt import: photograph the receipt, review the food lines the
 * AI found (English names, amounts, use-by dates), then add them all at once.
 * The photos are sent for reading and not stored; nothing is added until
 * "Add to pantry" is tapped.
 */
export function ReceiptImport({
  onAdded,
  onClose,
  onDone,
}: {
  /** Called once per item that was added, like a single scan; `tickedItemId` is the list item ticked off */
  onAdded: (item: PantryItem, tickedItemId: number | null, productName: string | null) => void;
  /** Leave without adding anything (back to the scanner) */
  onClose: () => void;
  /** Everything is added and the summary was acknowledged */
  onDone: () => void;
}) {
  const { getToken } = useAuth();
  const [stage, setStage] = useState<Stage>("capture");
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [preparing, setPreparing] = useState(false);
  /** Photos waiting in the cover editor; the first one is open */
  const [queue, setQueue] = useState<Photo[]>([]);
  const [parsed, setParsed] = useState<ReceiptParse | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [result, setResult] = useState<PantryBulkResult | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cameraInput = useRef<HTMLInputElement>(null);
  const galleryInput = useRef<HTMLInputElement>(null);
  const photosRef = useRef<Photo[]>([]);
  const nextId = useRef(1);
  const abort = useRef<AbortController | null>(null);

  const alive = useRef(true);

  photosRef.current = photos;
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      abort.current?.abort();
      photosRef.current.forEach((p) => URL.revokeObjectURL(p.url));
    };
  }, []);

  // ── capture ────────────────────────────────────────────────────────────────

  async function addPhotos(list: FileList | null) {
    const files = Array.from(list ?? []).slice(0, MAX_PHOTOS - photosRef.current.length);
    if (files.length === 0) return;
    setError(null);
    setPreparing(true);
    try {
      const added: Photo[] = [];
      for (const file of files) {
        try {
          const small = await downscaleImage(file);
          const photo: Photo = { id: nextId.current++, source: small, bands: [], file: small, url: URL.createObjectURL(small) };
          setPhotos((prev) => [...prev, photo]);
          added.push(photo);
        } catch {
          setError("Couldn't open one of those photos. Try a regular JPEG or PNG photo instead.");
        }
      }
      // every new photo goes through the cover editor before it can be sent
      if (added.length > 0) setQueue((q) => [...q, ...added]);
    } finally {
      setPreparing(false);
    }
  }

  function removePhoto(id: number) {
    setQueue((q) => q.filter((p) => p.id !== id));
    setPhotos((prev) => {
      const gone = prev.find((p) => p.id === id);
      if (gone) URL.revokeObjectURL(gone.url);
      return prev.filter((p) => p.id !== id);
    });
  }

  /** Black the bands out of the photo; the editor stays busy until this has finished */
  async function applyCover(photo: Photo, bands: CoverBand[]) {
    try {
      const file = await coverBands(photo.source, bands); // the source itself when there are no bands
      const url = URL.createObjectURL(file);
      setPhotos((prev) =>
        prev.map((p) => {
          if (p.id !== photo.id) return p;
          URL.revokeObjectURL(p.url);
          return { ...p, bands, file, url };
        })
      );
    } catch {
      // never send a photo whose cover could not be applied
      removePhoto(photo.id);
      setError("Couldn't cover that photo, so it was removed. Please add it again.");
    }
    setQueue((q) => q.slice(1));
  }

  async function read() {
    if (photos.length === 0 || preparing || queue.length > 0 || stage === "reading") return;
    setStage("reading");
    setError(null);
    const controller = new AbortController();
    abort.current = controller;
    const timer = setTimeout(() => controller.abort(), READ_TIMEOUT_MS);
    try {
      const token = await getToken();
      const res = await pantryApi.readReceipt(
        photos.map((p) => p.file),
        token,
        controller.signal
      );
      setParsed(res);
      setRows(res.lines.map(toRow));
      setStage("review");
    } catch (err) {
      if (!alive.current) return; // closed while reading
      setError(errorText(err));
      setStage("capture");
    } finally {
      clearTimeout(timer);
    }
  }

  // ── review ─────────────────────────────────────────────────────────────────

  function patch(index: number, change: Partial<Row>) {
    setRows((prev) => prev.map((r, i) => (i === index ? { ...r, ...change } : r)));
  }

  const chosen = rows.filter((r) => r.selected && r.name.trim());

  async function add() {
    if (chosen.length === 0 || saving) return;
    setSaving(true);
    setError(null);
    const used = new Set<number>(); // two lines must not tick the same list item
    const items: PantryItemCreate[] = chosen.map((r) => {
      const match = r.tick ? r.line.shopping_matches[0] : undefined;
      let tickId: number | undefined;
      if (match && !used.has(match.id)) {
        used.add(match.id);
        tickId = match.id;
      }
      const qty = parseFloat(r.qty);
      return {
        normalized_name: r.name.trim(),
        quantity: Number.isFinite(qty) && qty > 0 ? qty : undefined,
        unit: r.unit.trim() || undefined,
        // a renamed item gets its category worked out again from the new name
        category: r.nameEdited ? undefined : r.line.category ?? undefined,
        expires_on: r.expiry || undefined,
        product_name: r.line.product_name ?? undefined,
        shopping_item_id: tickId,
      };
    });
    try {
      const token = await getToken();
      const res = await pantryApi.createBulk(items, token);
      res.entries.forEach((e) => onAdded(e.item, e.ticked_shopping_item_id, e.product_name));
      setResult(res);
      setStage("done");
    } catch (err) {
      setError(err instanceof Error ? `Couldn't add them: ${err.message}` : "Couldn't add them.");
    } finally {
      setSaving(false);
    }
  }

  // ── view ───────────────────────────────────────────────────────────────────

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Add items from a receipt"
      className="fixed inset-0 z-[70] flex flex-col bg-background"
    >
      <div className="flex items-center justify-between border-b border-dashed border-border px-4 py-3">
        <h2 className="text-base font-semibold text-foreground">Receipt</h2>
        {stage === "capture" && (
          <button
            onClick={onClose}
            className="rounded-xl border border-border bg-card px-4 py-1.5 text-sm font-medium text-foreground"
          >
            Cancel
          </button>
        )}
        {stage === "review" && (
          <button
            onClick={() => {
              setError(null);
              setStage("capture");
            }}
            className="rounded-xl border border-border bg-card px-4 py-1.5 text-sm font-medium text-foreground"
          >
            Back
          </button>
        )}
      </div>

      {queue[0] && (
        <ReceiptCoverEditor
          key={queue[0].id}
          source={queue[0].source}
          initial={queue[0].bands}
          index={photos.findIndex((p) => p.id === queue[0].id) + 1}
          total={photos.length}
          onDone={(bands) => applyCover(queue[0], bands)}
          onSkip={() => setQueue((q) => q.slice(1))}
        />
      )}

      {/* ── capture ── */}
      {stage === "capture" && (
        <div className="flex-1 overflow-y-auto px-4 pb-8 pt-4">
          <p className="text-sm text-muted-foreground">
            Lay the receipt flat in good light and fit its full width in the frame. For a long receipt, take up to{" "}
            {MAX_PHOTOS} photos from top to bottom.
          </p>

          <aside className="mt-4 flex gap-3 rounded-xl border border-dashed border-border bg-card p-3">
            <LockClosedIcon className="mt-0.5 h-5 w-5 flex-shrink-0 text-primary" aria-hidden="true" />
            <div className="space-y-1.5 text-xs text-muted-foreground">
              <p className="text-sm font-semibold text-foreground">Keep card details out of the photo</p>
              <p>
                After each photo you can{" "}
                <strong className="font-semibold text-foreground">black out the card-payment part</strong> (card and
                loyalty-card numbers) with your finger. It is covered on your phone, before anything is sent. The food
                lines are at the top.
              </p>
              <p>
                The rest of the photo goes to an AI service (OpenRouter) to be read, so anything still visible on it is
                seen there. OpenRouter is asked to use only providers that don&apos;t collect data. This server
                doesn&apos;t keep the photo. Delete the original from your phone&apos;s gallery afterwards: the camera
                app keeps an uncovered copy.
              </p>
            </div>
          </aside>

          <div className="mt-4 grid grid-cols-2 gap-2">
            <button
              onClick={() => cameraInput.current?.click()}
              disabled={photos.length >= MAX_PHOTOS || preparing}
              className="flex items-center justify-center gap-2 rounded-xl bg-primary py-3 text-sm font-semibold text-primary-foreground disabled:opacity-40"
            >
              <CameraIcon className="h-5 w-5" aria-hidden="true" />
              Take photo
            </button>
            <button
              onClick={() => galleryInput.current?.click()}
              disabled={photos.length >= MAX_PHOTOS || preparing}
              className="flex items-center justify-center gap-2 rounded-xl border border-border bg-card py-3 text-sm font-medium text-foreground disabled:opacity-40"
            >
              <PhotoIcon className="h-5 w-5" aria-hidden="true" />
              From gallery
            </button>
          </div>
          <input
            ref={cameraInput}
            type="file"
            accept="image/*"
            capture="environment"
            hidden
            onChange={(e) => {
              void addPhotos(e.target.files);
              e.target.value = "";
            }}
          />
          <input
            ref={galleryInput}
            type="file"
            accept="image/*"
            multiple
            hidden
            onChange={(e) => {
              void addPhotos(e.target.files);
              e.target.value = "";
            }}
          />

          {photos.length > 0 && (
            <ul className="mt-5 flex gap-3">
              {photos.map((p, i) => (
                <li key={p.id} className="relative h-28 w-20 flex-shrink-0">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={p.url}
                    alt={`Receipt photo ${i + 1}`}
                    className="h-full w-full rounded-lg border border-border object-cover"
                  />
                  <button
                    onClick={() => removePhoto(p.id)}
                    aria-label={`Remove photo ${i + 1}`}
                    className="absolute -right-2 -top-2 rounded-full border border-border bg-card p-1 text-muted-foreground shadow"
                  >
                    <XMarkIcon className="h-4 w-4" aria-hidden="true" />
                  </button>
                  <button
                    onClick={() => setQueue([p])}
                    disabled={preparing}
                    className="absolute inset-x-1 bottom-1 flex items-center justify-center gap-1 rounded-md bg-card/90 py-1 text-[10px] font-medium text-foreground shadow disabled:opacity-40"
                  >
                    <EyeSlashIcon className="h-3 w-3" aria-hidden="true" />
                    {p.bands.length > 0 ? `${p.bands.length} covered` : "Cover"}
                  </button>
                </li>
              ))}
              {preparing && (
                <li className="flex h-28 w-20 flex-shrink-0 animate-pulse items-center justify-center rounded-lg border border-dashed border-border text-xs text-muted-foreground">
                  …
                </li>
              )}
            </ul>
          )}

          {error && (
            <p className="mt-4 rounded-xl border border-red-500/30 bg-red-500/10 p-2 text-xs text-red-400">{error}</p>
          )}

          <button
            onClick={() => void read()}
            disabled={photos.length === 0 || preparing || queue.length > 0}
            className="mt-6 w-full rounded-xl bg-primary py-3 text-sm font-semibold text-primary-foreground disabled:opacity-40"
          >
            Read receipt
          </button>

          <p className="mt-4 text-xs text-muted-foreground">
            You review everything before it goes into the pantry.
          </p>
        </div>
      )}

      {/* ── reading ── */}
      {stage === "reading" && (
        <div className="flex flex-1 flex-col items-center justify-center px-8 text-center" role="status">
          <div className="w-48 space-y-2.5 rounded-lg border border-dashed border-border bg-card p-4" aria-hidden="true">
            {[88, 64, 76, 52, 70].map((w, i) => (
              <div
                key={i}
                className="h-2 animate-pulse rounded-full bg-muted-foreground/25"
                style={{ width: `${w}%`, animationDelay: `${i * 140}ms` }}
              />
            ))}
          </div>
          <p className="mt-6 text-sm font-medium text-foreground">Reading your receipt…</p>
          <p className="mt-1 text-xs text-muted-foreground">This usually takes 5 to 15 seconds.</p>
        </div>
      )}

      {/* ── review ── */}
      {stage === "review" && parsed && (
        <>
          <div className="flex-1 overflow-y-auto px-4 pb-6 pt-4">
            <div className="flex items-baseline justify-between gap-3">
              <h3 className={sectionLabel}>
                {parsed.store ?? "Receipt"} · {longDate(parsed.purchase_date)}
              </h3>
              <button
                onClick={() => {
                  const all = rows.every((r) => r.selected);
                  setRows((prev) => prev.map((r) => ({ ...r, selected: !all })));
                }}
                className="flex-shrink-0 text-xs font-medium text-primary"
              >
                {rows.every((r) => r.selected) ? "Select none" : "Select all"}
              </button>
            </div>
            {!parsed.date_from_receipt && (
              <p className="mt-1 text-xs text-muted-foreground">
                No date found on the photo, so use-by dates count from today.
              </p>
            )}

            <ul className="mt-3 space-y-3">
              {rows.map((r, i) => {
                const match = r.line.shopping_matches[0];
                return (
                  <li
                    key={i}
                    className={cn(
                      "rounded-2xl border border-border bg-card p-3 transition-opacity",
                      !r.selected && "opacity-55"
                    )}
                  >
                    <div className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={r.selected}
                        onChange={(e) => patch(i, { selected: e.target.checked })}
                        aria-label={`Add ${r.name || "this item"}`}
                        className="h-5 w-5 flex-shrink-0 accent-[hsl(var(--primary))]"
                      />
                      <IngredientIcon icon={r.line.icon} category={r.line.category} size="sm" />
                      <input
                        type="text"
                        value={r.name}
                        onChange={(e) => patch(i, { name: e.target.value, nameEdited: true })}
                        aria-label="Pantry name"
                        className={cn(field, "font-semibold capitalize")}
                      />
                    </div>

                    <p className="mt-1.5 truncate pl-7 font-mono text-[11px] uppercase tracking-wide text-muted-foreground">
                      {r.line.text || r.line.product_name}
                    </p>
                    {r.line.possible_duplicate && (
                      <p className="mt-1 pl-7 text-xs text-warning">Maybe already added by scanning</p>
                    )}

                    <div className="mt-2 grid grid-cols-6 gap-2 pl-7">
                      <input
                        type="number"
                        inputMode="decimal"
                        value={r.qty}
                        onChange={(e) => patch(i, { qty: e.target.value })}
                        placeholder="Qty"
                        aria-label="Quantity"
                        min="0"
                        step="any"
                        className={cn(field, "col-span-2")}
                      />
                      <input
                        type="text"
                        value={r.unit}
                        onChange={(e) => patch(i, { unit: e.target.value })}
                        placeholder="unit (g, ml…)"
                        aria-label="Unit"
                        className={cn(field, "col-span-4")}
                      />
                      <label className="col-span-6 text-xs text-muted-foreground">
                        Use by
                        <input
                          type="date"
                          value={r.expiry}
                          onChange={(e) => patch(i, { expiry: e.target.value })}
                          className={cn(field, "mt-1")}
                        />
                      </label>
                    </div>

                    {match && (
                      <label className="mt-2 flex items-center gap-2 pl-7 text-xs text-foreground">
                        <input
                          type="checkbox"
                          checked={r.tick}
                          onChange={(e) => patch(i, { tick: e.target.checked })}
                          className="h-4 w-4 accent-[hsl(var(--primary))]"
                        />
                        <span>
                          Ticks <strong className="font-semibold capitalize">{match.name}</strong>
                          {match.amount != null ? ` (${amountText(match.amount, match.unit)})` : ""} on your list
                        </span>
                      </label>
                    )}
                  </li>
                );
              })}
            </ul>

            {error && (
              <p className="mt-4 rounded-xl border border-red-500/30 bg-red-500/10 p-2 text-xs text-red-400">{error}</p>
            )}
          </div>

          <div className="border-t border-dashed border-border bg-background px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
            <button
              onClick={() => void add()}
              disabled={chosen.length === 0 || saving}
              className="w-full rounded-xl bg-primary py-3 text-sm font-semibold text-primary-foreground disabled:opacity-40"
            >
              {saving
                ? "Adding…"
                : chosen.length === 0
                  ? "Nothing selected"
                  : `Add ${chosen.length} ${chosen.length === 1 ? "item" : "items"} to pantry`}
            </button>
          </div>
        </>
      )}

      {/* ── done ── */}
      {stage === "done" && result && (
        <div className="flex flex-1 flex-col items-center justify-center px-8 text-center">
          <span className="flex h-14 w-14 items-center justify-center rounded-full bg-primary/15 text-primary">
            <CheckIcon className="h-7 w-7" aria-hidden="true" />
          </span>
          <p className="mt-5 font-heading text-lg font-semibold text-foreground">
            {[
              `Added ${result.added}`,
              result.merged > 0 ? `merged ${result.merged}` : null,
              result.ticked > 0 ? `ticked ${result.ticked} on your list` : null,
            ]
              .filter(Boolean)
              .join(", ")}
          </p>
          <p className="mt-1 text-sm text-muted-foreground">Everything is in your pantry now.</p>
          <button
            onClick={onDone}
            className="mt-8 w-full max-w-xs rounded-xl bg-primary py-3 text-sm font-semibold text-primary-foreground"
          >
            Done
          </button>
        </div>
      )}
    </div>
  );
}
