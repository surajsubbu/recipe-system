"use client";

import { useState, useEffect, useRef } from "react";

/**
 * Debounce a value — only updates after `delay` ms of inactivity.
 */
export function useDebounce<T>(value: T, delay: number): T {
  const [debouncedValue, setDebouncedValue] = useState<T>(value);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedValue(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);

  return debouncedValue;
}

/**
 * Screen Wake Lock — keeps the display on while active.
 * Returns { supported, active, request, release }.
 *
 * The browser drops the lock whenever the page is hidden (app switch, screen
 * off); while the caller still wants it, it's re-acquired when visible again.
 */
export function useWakeLock() {
  const [supported, setSupported] = useState(false);
  const [active, setActive] = useState(false);
  const lockRef = useRef<WakeLockSentinel | null>(null);
  const wantedRef = useRef(false);

  // navigator doesn't exist during server rendering
  useEffect(() => {
    setSupported(typeof navigator !== "undefined" && "wakeLock" in navigator);
  }, []);

  async function acquire() {
    if (lockRef.current || typeof navigator === "undefined" || !("wakeLock" in navigator)) return;
    try {
      const lock = await navigator.wakeLock.request("screen");
      lockRef.current = lock;
      setActive(true);
      lock.addEventListener("release", () => {
        if (lockRef.current === lock) lockRef.current = null;
        setActive(false);
      });
    } catch {
      // permission denied or page not visible — retried on next visibility change
    }
  }

  /** Returns true if the screen will actually stay on */
  async function request(): Promise<boolean> {
    wantedRef.current = true;
    await acquire();
    return lockRef.current !== null;
  }

  async function release() {
    wantedRef.current = false;
    try {
      await lockRef.current?.release();
    } catch {
      // ignore
    }
    lockRef.current = null;
    setActive(false);
  }

  useEffect(() => {
    function onVisible() {
      if (document.visibilityState === "visible" && wantedRef.current) acquire();
    }
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      lockRef.current?.release().catch(() => {});
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return { supported, active, request, release };
}

/**
 * Local storage state hook with SSR safety.
 */
export function useLocalStorage<T>(key: string, initialValue: T) {
  const [stored, setStored] = useState<T>(() => {
    if (typeof window === "undefined") return initialValue;
    try {
      const item = window.localStorage.getItem(key);
      return item ? (JSON.parse(item) as T) : initialValue;
    } catch {
      return initialValue;
    }
  });

  function setValue(value: T | ((val: T) => T)) {
    try {
      const next = value instanceof Function ? value(stored) : value;
      setStored(next);
      window.localStorage.setItem(key, JSON.stringify(next));
    } catch {
      // ignore
    }
  }

  return [stored, setValue] as const;
}
