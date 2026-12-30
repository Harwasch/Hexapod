import { useCallback, useEffect, useState } from "react";
import { SceneError } from "./api";
import { current, finished, readProgress, type ScanProgress } from "./progress";

/** While a build runs; a failed read waits longer. */
export const PROGRESS_POLL_MS = 2000;
const RETRY_MS = 5000;

/**
 * The stopped scan's progress, read every 2 s while a build or a Make it better job runs and
 * not at all once both are ready or failed. `refresh` starts it again (after a new job).
 * `null` while unknown, and for good where the API has no progress route (404).
 */
export function useScanProgress(scene: string, scan: string | null | undefined, stopped: boolean) {
  const [reading, setProgress] = useState<{
    scene: string;
    scan: string;
    progress: ScanProgress;
  } | null>(null);
  const [round, setRound] = useState(0);
  const refresh = useCallback(() => setRound((n) => n + 1), []);
  useEffect(() => {
    if (!scan || !stopped) {
      setProgress(null);
      return;
    }
    const id = scan;
    const request = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function tick() {
      try {
        const next = await readProgress(scene, id, request.signal);
        if (request.signal.aborted) return;
        setProgress({ scene, scan: id, progress: next });
        if (!finished(current(next)) || !finished(next))
          timer = setTimeout(() => void tick(), PROGRESS_POLL_MS);
        else if (next.failedStep === "uploading")
          // Its page may still try again.
          timer = setTimeout(() => void tick(), RETRY_MS);
      } catch (error) {
        if (request.signal.aborted) return;
        if (error instanceof SceneError && (error.status === 404 || error.status === 405)) {
          setProgress(null);
          return;
        }
        timer = setTimeout(() => void tick(), RETRY_MS);
      }
    }
    void tick();
    return () => {
      request.abort();
      clearTimeout(timer);
    };
  }, [scene, scan, stopped, round]);
  const progress =
    stopped && reading?.scene === scene && reading.scan === scan ? reading.progress : null;
  return { progress, refresh };
}
