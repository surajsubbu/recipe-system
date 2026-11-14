"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { ApiError, ingestApi } from "@/lib/api";
import type { IngestJobOut } from "@/lib/types";
import { cn } from "@/lib/utils";
import { LoadingSpinner } from "./LoadingSpinner";
import {
  CheckCircleIcon,
  ExclamationCircleIcon,
} from "@heroicons/react/24/solid";

interface JobStatusProps {
  jobId: string;
  onDone?: (recipeId: number) => void;
  onError?: (error: string) => void;
  className?: string;
}

const POLL_INTERVAL_MS = 2000;
const MAX_POLL_MS = 10 * 60 * 1000; // give up after 10 minutes

export function JobStatus({
  jobId,
  onDone,
  onError,
  className,
}: JobStatusProps) {
  const { getToken } = useAuth();
  const [job, setJob] = useState<IngestJobOut | null>(null);
  // Callbacks fire at most once per job, even if a late response arrives
  const settledRef = useRef(false);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const startedAt = Date.now();
    settledRef.current = false;

    function fail(message: string, status: IngestJobOut["status"] = "failed") {
      if (settledRef.current) return;
      settledRef.current = true;
      setJob((prev) => ({
        job_id: jobId,
        status,
        progress: prev?.progress ?? null,
        recipe_id: null,
        error: message,
      }));
      onError?.(message);
    }

    // Sequential polling: the next request starts only after the previous one
    // finished, so an old "running" reply can never overwrite "done".
    async function poll() {
      if (!active || settledRef.current) return;
      try {
        const token = await getToken();
        const data = await ingestApi.status(jobId, token);
        if (!active || settledRef.current) return;
        setJob(data);

        if (data.status === "done") {
          if (data.recipe_id) {
            settledRef.current = true;
            onDone?.(data.recipe_id);
          } else {
            fail("The import finished but no recipe was saved.");
          }
          return;
        }
        if (data.status === "failed") {
          fail(data.error ?? "Import failed");
          return;
        }
      } catch (err) {
        if (!active) return;
        if (err instanceof ApiError && err.status === 404) {
          fail("This import job no longer exists — please try again.");
          return;
        }
        // other errors (network blips) — keep polling
      }
      if (Date.now() - startedAt > MAX_POLL_MS) {
        fail("The import is taking too long. Check back in a few minutes — it may still finish.");
        return;
      }
      timer = setTimeout(poll, POLL_INTERVAL_MS);
    }

    poll();

    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [jobId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!job) {
    return (
      <div className={cn("flex items-center gap-3", className)}>
        <LoadingSpinner size="sm" />
        <span className="text-sm text-muted-foreground">Starting…</span>
      </div>
    );
  }

  const isActive = job.status === "pending" || job.status === "running";

  return (
    <div
      className={cn(
        "rounded-xl border p-4",
        job.status === "done" && "border-green-500/30 bg-green-500/10",
        job.status === "failed" && "border-red-500/30 bg-red-500/10",
        isActive && "border-border bg-muted",
        className
      )}
      role="status"
      aria-live="polite"
    >
      {/* Status row */}
      <div className="mb-3 flex items-center gap-3">
        {job.status === "done" && (
          <CheckCircleIcon className="h-5 w-5 flex-shrink-0 text-green-400" aria-hidden="true" />
        )}
        {job.status === "failed" && (
          <ExclamationCircleIcon className="h-5 w-5 flex-shrink-0 text-red-400" aria-hidden="true" />
        )}
        {isActive && <LoadingSpinner size="sm" label="" />}

        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium capitalize text-foreground">
            {job.status === "running" ? "Processing…" : job.status}
          </p>
          {job.error && (
            <p className="text-xs text-red-400">{job.error}</p>
          )}
        </div>
      </div>

      {/* Progress bar — shown while running or on done */}
      {(isActive || job.status === "done") && (
        <JobProgressBar job={job} />
      )}
    </div>
  );
}

// ─── Inline progress bar variant ─────────────────────────────────────────────

// Ordered milestones of the backend pipeline (matched against progress text)
const PROGRESS_STEPS = [
  "classifying",
  "fetching",
  "found recipe link",
  "transcri",
  "extracting",
  "scraping",
  "parsing",
  "normaliz",
  "saving",
];

function stepIndex(progress: string | null): number {
  if (!progress) return 0;
  const lc = progress.toLowerCase();
  const idx = PROGRESS_STEPS.findIndex((s) => lc.includes(s));
  return idx === -1 ? 0 : idx;
}

export function JobProgressBar({ job }: { job: IngestJobOut }) {
  // Never move backwards: steps run in different orders for web/YouTube/Instagram
  const maxIdx = useRef(0);
  maxIdx.current = Math.max(maxIdx.current, stepIndex(job.progress));
  const idx = maxIdx.current;
  const pct =
    job.status === "done"
      ? 100
      : job.status === "failed"
      ? 0
      : Math.round(((idx + 1) / PROGRESS_STEPS.length) * 100);

  return (
    <div className="space-y-1">
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={cn(
            "h-full rounded-full transition-all duration-500",
            job.status === "failed" ? "bg-red-500" : "bg-primary"
          )}
          style={{ width: `${pct}%` }}
          role="progressbar"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
        />
      </div>
      <p className="text-xs text-muted-foreground">{job.progress ?? "Queued…"}</p>
    </div>
  );
}
