"use client";

import { useEffect, useRef, useState } from "react";
import type { CoverBand } from "@/lib/image";

/** Drags shorter than this (as a share of the photo's height) count as a tap, not a new band */
const MIN_BAND = 0.015;

const clamp01 = (n: number) => Math.min(1, Math.max(0, n));

/**
 * Full-screen editor for blacking out private parts of a receipt photo (card number,
 * loyalty-card number) before it is uploaded. Drag your finger down over a stretch of the
 * photo to cover it; tap a covered stretch to uncover it. Bands span the full width, so only
 * the vertical position matters. Nothing is changed here: the bands are handed back and the
 * caller paints them into the image.
 */
export function ReceiptCoverEditor({
  source,
  initial,
  index,
  total,
  onDone,
  onSkip,
}: {
  source: File;
  initial: CoverBand[];
  /** 1-based position among the photos being reviewed, for the heading */
  index: number;
  total: number;
  /** Resolves once the cover has been painted into the photo; the editor stays busy until then */
  onDone: (bands: CoverBand[]) => Promise<void>;
  /** Leave the photo as it was */
  onSkip: () => void;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [bands, setBands] = useState<CoverBand[]>(initial);
  const [drag, setDrag] = useState<{ from: number; to: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const img = useRef<HTMLImageElement>(null);

  useEffect(() => {
    const u = URL.createObjectURL(source);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [source]);

  /** Vertical position inside the photo (0 top, 1 bottom) for a pointer's screen position */
  function at(clientY: number): number {
    const r = img.current?.getBoundingClientRect();
    return r && r.height > 0 ? clamp01((clientY - r.top) / r.height) : 0;
  }

  function down(e: React.PointerEvent<HTMLDivElement>) {
    if (busy || (e.pointerType === "mouse" && e.button !== 0)) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const y = at(e.clientY);
    setDrag({ from: y, to: y });
  }

  function move(e: React.PointerEvent<HTMLDivElement>) {
    if (drag) setDrag({ from: drag.from, to: at(e.clientY) });
  }

  function up() {
    if (!drag) return;
    const top = Math.min(drag.from, drag.to);
    const bottom = Math.max(drag.from, drag.to);
    if (bottom - top >= MIN_BAND) {
      setBands((prev) => [...prev, { top, bottom }]);
    } else {
      // a tap: uncover whatever band is under the finger
      setBands((prev) => prev.filter((b) => !(drag.from >= b.top && drag.from <= b.bottom)));
    }
    setDrag(null);
  }

  async function finish() {
    if (busy) return;
    setBusy(true);
    try {
      await onDone(bands);
    } finally {
      setBusy(false);
    }
  }

  const preview = drag ? { top: Math.min(drag.from, drag.to), bottom: Math.max(drag.from, drag.to) } : null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Cover private parts of the receipt photo"
      className="fixed inset-0 z-[80] flex flex-col bg-background"
    >
      <div className="flex items-center justify-between border-b border-dashed border-border px-4 py-3">
        <div>
          <h2 className="text-base font-semibold text-foreground">Cover private parts</h2>
          {total > 1 && (
            <p className="text-xs text-muted-foreground">
              Photo {index} of {total}
            </p>
          )}
        </div>
        <button
          onClick={onSkip}
          disabled={busy}
          className="rounded-xl border border-border bg-card px-4 py-1.5 text-sm font-medium text-foreground disabled:opacity-40"
        >
          Skip
        </button>
      </div>

      <div className="flex min-h-0 flex-1 items-center justify-center overflow-hidden px-4 py-3">
        {url && (
          <div
            className="relative touch-none select-none"
            onPointerDown={down}
            onPointerMove={move}
            onPointerUp={up}
            onPointerCancel={() => setDrag(null)}
            aria-label="Receipt photo: drag down over anything private to cover it"
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              ref={img}
              src={url}
              alt="Receipt photo"
              draggable={false}
              className="block max-h-[calc(100dvh-17rem)] max-w-[calc(100vw-2rem)] rounded-md border border-border"
            />
            {bands.map((b, i) => (
              <div
                key={i}
                data-cover-band
                className="pointer-events-none absolute inset-x-0 flex items-center justify-center bg-black text-[10px] uppercase tracking-widest text-white/70 outline outline-2 outline-primary"
                style={{ top: `${b.top * 100}%`, height: `${(b.bottom - b.top) * 100}%` }}
              >
                covered
              </div>
            ))}
            {preview && (
              <div
                className="pointer-events-none absolute inset-x-0 bg-black/70 outline-dashed outline-2 outline-primary"
                style={{ top: `${preview.top * 100}%`, height: `${(preview.bottom - preview.top) * 100}%` }}
              />
            )}
          </div>
        )}
      </div>

      <div className="border-t border-dashed border-border bg-background px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3">
        <p className="text-xs text-muted-foreground">
          Drag your finger down over anything private (card number, loyalty-card number) to black it out. Drag to the end
          of the photo to hide the whole payment part. Tap a covered area to uncover it. It is blacked out on your phone,
          before anything is sent.
        </p>
        <div className="mt-3 flex gap-2">
          <button
            onClick={() => setBands((prev) => [...prev, { top: 2 / 3, bottom: 1 }])}
            disabled={busy}
            className="rounded-xl border border-border bg-card px-3 py-2.5 text-xs font-medium text-foreground disabled:opacity-40"
          >
            Cover bottom third
          </button>
          <button
            onClick={() => setBands((prev) => prev.slice(0, -1))}
            disabled={busy || bands.length === 0}
            className="rounded-xl border border-border bg-card px-3 py-2.5 text-xs font-medium text-foreground disabled:opacity-40"
          >
            Undo
          </button>
          <button
            onClick={() => void finish()}
            disabled={busy || !url}
            className="flex-1 rounded-xl bg-primary py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-40"
          >
            {busy ? "Covering…" : bands.length > 0 ? "Cover and continue" : "Nothing to cover"}
          </button>
        </div>
      </div>
    </div>
  );
}
