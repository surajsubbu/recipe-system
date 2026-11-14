"use client";

import { useEffect, useRef, useState } from "react";
import { BoltIcon, BoltSlashIcon } from "@heroicons/react/24/outline";
import { cn } from "@/lib/utils";

const FORMATS = ["ean_13", "ean_8", "upc_a", "upc_e"] as const;
const SCAN_EVERY_MS = 250;
/** Ignore the same code for this long, so one product isn't added three times */
const REPEAT_GUARD_MS = 3000;

interface Detector {
  detect: (source: HTMLVideoElement) => Promise<{ rawValue: string }[]>;
}

/**
 * Chrome on Android has a native BarcodeDetector. Everywhere else (Firefox,
 * iPhone) we use a WebAssembly decoder, served from our own origin so scanning
 * doesn't depend on a CDN and keeps working on a weak supermarket signal.
 */
async function createDetector(): Promise<Detector> {
  const Native = (window as unknown as { BarcodeDetector?: any }).BarcodeDetector; // eslint-disable-line @typescript-eslint/no-explicit-any
  if (Native) {
    try {
      const supported: string[] = await Native.getSupportedFormats();
      const formats = FORMATS.filter((f) => supported.includes(f));
      if (formats.length > 0) return new Native({ formats });
    } catch {
      /* fall through to the WASM decoder */
    }
  }
  const { BarcodeDetector, prepareZXingModule } = await import("barcode-detector/ponyfill");
  prepareZXingModule({
    overrides: {
      locateFile: (path: string, prefix: string) =>
        path.endsWith(".wasm") ? "/zxing_reader.wasm" : prefix + path,
    },
  });
  return new BarcodeDetector({ formats: [...FORMATS] });
}

function cameraErrorMessage(err: unknown): string {
  const name = err instanceof DOMException ? err.name : "";
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Camera permission was denied. Allow camera access for this site (or app) in your phone settings, then try again.";
  if (name === "NotFoundError" || name === "OverconstrainedError")
    return "No camera found on this device.";
  if (name === "NotReadableError")
    return "The camera is being used by another app.";
  return "Couldn't start the camera.";
}

export function BarcodeScanner({
  onDetect,
  paused = false,
  className,
}: {
  onDetect: (code: string) => void;
  /** While true the camera keeps running but detections are ignored */
  paused?: boolean;
  className?: string;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const trackRef = useRef<MediaStreamTrack | null>(null);
  const pausedRef = useRef(paused);
  const onDetectRef = useRef(onDetect);
  const lastSeen = useRef<{ code: string; at: number }>({ code: "", at: 0 });
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [torchOn, setTorchOn] = useState(false);
  const [torchAvailable, setTorchAvailable] = useState(false);

  onDetectRef.current = onDetect;
  useEffect(() => {
    pausedRef.current = paused;
    // Give the shopper a moment to move the product away before it can re-trigger
    if (!paused) lastSeen.current.at = Date.now();
  }, [paused]);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    let stream: MediaStream | undefined;

    (async () => {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        setError("The camera needs a secure (https) connection.");
        return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 } },
          audio: false,
        });
      } catch (err) {
        if (!cancelled) setError(cameraErrorMessage(err));
        return;
      }
      if (cancelled) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }

      const track = stream.getVideoTracks()[0];
      trackRef.current = track;
      const caps = (track.getCapabilities?.() ?? {}) as { torch?: boolean };
      setTorchAvailable(!!caps.torch);

      const video = videoRef.current;
      if (!video) return;
      video.srcObject = stream;
      try {
        await video.play();
      } catch {
        /* autoplay races are harmless; the stream is already attached */
      }

      let detector: Detector;
      try {
        detector = await createDetector();
      } catch {
        if (!cancelled) setError("Couldn't load the barcode reader.");
        return;
      }
      if (cancelled) return;
      setReady(true);

      let busy = false;
      timer = setInterval(async () => {
        if (busy || pausedRef.current || video.readyState < 2) return;
        busy = true;
        try {
          const found = await detector.detect(video);
          const code = found[0]?.rawValue;
          const now = Date.now();
          const last = lastSeen.current;
          if (code && (code !== last.code || now - last.at > REPEAT_GUARD_MS)) {
            lastSeen.current = { code, at: now };
            navigator.vibrate?.(60);
            onDetectRef.current(code);
          } else if (code) {
            lastSeen.current.at = now; // still in view — keep the guard alive
          }
        } catch {
          /* a failed frame is fine, try the next one */
        } finally {
          busy = false;
        }
      }, SCAN_EVERY_MS);
    })();

    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
      stream?.getTracks().forEach((t) => t.stop());
      trackRef.current = null;
    };
  }, []);

  async function toggleTorch() {
    const track = trackRef.current;
    if (!track) return;
    const next = !torchOn;
    try {
      await track.applyConstraints({ advanced: [{ torch: next } as MediaTrackConstraintSet] });
      setTorchOn(next);
    } catch {
      setTorchAvailable(false);
    }
  }

  return (
    <div className={cn("relative overflow-hidden bg-black", className)}>
      <video
        ref={videoRef}
        muted
        playsInline
        className="h-full w-full object-cover"
        aria-label="Camera preview"
      />

      {error ? (
        <div className="absolute inset-0 flex items-center justify-center p-6 text-center">
          <p className="max-w-xs text-sm text-white/90">{error}</p>
        </div>
      ) : (
        <>
          {/* Viewfinder — wide, because supermarket barcodes are */}
          <div className="pointer-events-none absolute inset-x-[10%] inset-y-[22%] rounded-2xl border-2 border-white/70">
            {ready && !paused && (
              <span className="animate-scan-sweep absolute inset-x-2 h-0.5 rounded-full bg-primary shadow-[0_0_12px_hsl(var(--primary))]" />
            )}
          </div>
          {!ready && (
            <p className="absolute inset-x-0 bottom-3 text-center text-xs text-white/70">Starting camera…</p>
          )}
          {torchAvailable && (
            <button
              type="button"
              onClick={toggleTorch}
              aria-label={torchOn ? "Turn torch off" : "Turn torch on"}
              aria-pressed={torchOn}
              className={cn(
                "absolute bottom-3 right-3 flex h-10 w-10 items-center justify-center rounded-full backdrop-blur",
                torchOn ? "bg-primary text-primary-foreground" : "bg-black/50 text-white"
              )}
            >
              {torchOn ? <BoltIcon className="h-5 w-5" aria-hidden="true" /> : <BoltSlashIcon className="h-5 w-5" aria-hidden="true" />}
            </button>
          )}
        </>
      )}
    </div>
  );
}
