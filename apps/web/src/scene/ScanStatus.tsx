import { useEffect, useId, useState } from "react";
import { Check, CircleAlert } from "lucide-react";
import { current, fractionOf, label, progressWord, stagesOf, type ScanProgress } from "./progress";

/** How long a finished build keeps its "Ready" after it last changed. */
const READY_SHOW_MS = 10 * 60000;

/** A single line over the live scene. Keep the detailed reading for hover and speech. */
export function ScanStatus({
  online,
  history,
  recording,
  arriving,
  empty,
  progress,
  retry,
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
  retry?: () => Promise<void>;
}) {
  const description = useId();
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
          {retry && <Retry key={job.updatedAt} run={retry} />}
        </div>
      );
    if (job.step === "ready")
      return readyUntil > now ? (
        <div role="status" className="scan-status" data-step="ready">
          <Check aria-hidden />
          Ready
        </div>
      ) : null;
    const fraction = fractionOf(job);
    const words = label(job);
    const stages = stagesOf(job);
    const complete = job.step === "uploading" && fraction === 1;
    const paused = job.pace === "waiting" || job.pace === "restarting";
    return (
      <>
        {stages && (
          <span hidden id={description}>
            {stages}
          </span>
        )}
        <div
          role="status"
          className="scan-status"
          data-step={job.step}
          data-pace={job.pace ?? undefined}
          aria-label={words}
          title={words}
          aria-describedby={stages ? description : undefined}
        >
          {complete && <Check aria-hidden />}
          {progressWord(job)}
          {!complete && !paused && fraction !== null && (
            <span className="scan-meter" aria-hidden>
              <i style={{ transform: `scaleX(${fraction})` }} />
            </span>
          )}
        </div>
      </>
    );
  }
  if (recording && arriving) return null;
  if (recording || empty)
    return (
      <div role="status" className="scan-status" data-step="waiting">
        <i aria-hidden />
        Waiting for phone
      </div>
    );
  return null;
}

function Retry({ run }: { run: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  return (
    <button
      disabled={busy}
      onClick={() => {
        setBusy(true);
        setFailed(false);
        void run()
          .catch(() => setFailed(true))
          .finally(() => setBusy(false));
      }}
    >
      {failed ? "Retry failed" : "Retry"}
    </button>
  );
}
