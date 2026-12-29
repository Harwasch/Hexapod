import { useEffect, useState } from "react";
import { Check, CircleAlert, LoaderCircle } from "lucide-react";
import { bar, current, fractionOf, label, type ScanProgress } from "./progress";

/** How long a finished build keeps its "Ready" after it last changed. */
const READY_SHOW_MS = 10 * 60000;

/**
 * The place's one status line: Live or Waiting for phone while a scan records, then the step
 * bar of its build (or of a Higher quality job), failures in words. Labels only.
 */
export function ScanStatus({
  online,
  history,
  recording,
  arriving,
  empty,
  progress,
}: {
  online: boolean;
  history: boolean;
  /** A scan has started and not stopped. */
  recording: boolean;
  /** Data is coming from a sensor now. */
  arriving: boolean;
  /** No sensor and nothing committed yet. */
  empty: boolean;
  progress: ScanProgress | null;
}) {
  const job = progress && current(progress);
  const readyUntil = job?.step === "ready" ? Date.parse(job.updatedAt) + READY_SHOW_MS : Number.NaN;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!Number.isFinite(readyUntil)) return;
    const wait = readyUntil - Date.now();
    if (wait <= 0) return;
    const timer = setTimeout(() => setNow(Date.now()), wait + 50);
    return () => clearTimeout(timer);
  }, [readyUntil]);
  if (history || !online) return null;
  if (job) {
    if (job.step === "failed")
      return (
        <div
          role="status"
          className="scan-status"
          data-step="failed"
          title={job.error ?? undefined}
        >
          <CircleAlert aria-hidden />
          {label(job)}
        </div>
      );
    if (job.step === "ready")
      return readyUntil > now ? (
        <div role="status" className="scan-status" data-step="ready">
          <Check aria-hidden />
          Ready
        </div>
      ) : null;
    const { steps, at } = bar(job);
    const fraction = fractionOf(job);
    return (
      <div
        role="status"
        className="scan-status"
        data-step={job.step}
        data-pace={job.pace ?? undefined}
        aria-label={label(job)}
      >
        <ol>
          {steps.map((step, i) => (
            <li key={step} data-state={i < at ? "done" : i === at ? "current" : "next"}>
              {i < at || (i === 0 && fraction === 1) ? (
                <Check aria-hidden />
              ) : i === at ? (
                <LoaderCircle className="spin" aria-hidden />
              ) : null}
              {i === at ? label(job) : step}
              {i === at && fraction !== null && !(i === 0 && fraction === 1) && (
                <span className="scan-meter" aria-hidden>
                  <i style={{ transform: `scaleX(${fraction})` }} />
                </span>
              )}
            </li>
          ))}
        </ol>
      </div>
    );
  }
  if (recording && arriving)
    return (
      <div role="status" className="scan-status" data-step="live">
        <i className="red pulse" aria-hidden />
        Live
      </div>
    );
  if (recording || empty)
    return (
      <div role="status" className="scan-status" data-step="waiting">
        <i aria-hidden />
        Waiting for phone
      </div>
    );
  return null;
}
