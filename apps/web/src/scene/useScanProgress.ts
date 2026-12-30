import { useCallback, useEffect, useState } from "react";
import { SceneError } from "./api";
import { current, finished, readProgress, type ScanProgress } from "./progress";

/** While a build runs; a failed read waits longer. */
export const PROGRESS_POLL_MS = 2000;
const RETRY_MS = 5000;
const CARD_POLL_MS = 10000;

/**
 * The stopped scan's progress, read every 2 s (10 s on visible cards) while a build runs and
 * not at all once both are ready or failed. `refresh` starts it again (after a new job).
 * `null` while unknown, and for good where the API has no progress route (404).
 */
export function useScanProgress(
  scene: string,
  scan: string | null | undefined,
  stopped: boolean,
  cardVisible?: boolean,
) {
  const [reading, setProgress] = useState<{
    scene: string;
    scan: string;
    progress: ScanProgress;
  } | null>(null);
  const [round, setRound] = useState(0);
  const refresh = useCallback(() => setRound((n) => n + 1), []);
  const progress =
    stopped && reading?.scene === scene && reading.scan === scan ? reading.progress : null;
  const card = cardVisible !== undefined;
  const done = card && !!progress && finished(progress) && finished(current(progress));
  useEffect(() => {
    if (!scan || !stopped) {
      setProgress(null);
      return;
    }
    if (cardVisible === false || done) return;
    const id = scan;
    let request: AbortController | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function tick() {
      const { signal } = (request = new AbortController());
      try {
        const next = await readProgress(scene, id, signal);
        if (signal.aborted) return;
        setProgress({ scene, scan: id, progress: next });
        if (!finished(current(next)) || !finished(next))
          timer = setTimeout(() => void tick(), card ? CARD_POLL_MS : PROGRESS_POLL_MS);
        else if (!card && next.failedStep === "uploading")
          // Its page may still try again.
          timer = setTimeout(() => void tick(), RETRY_MS);
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof SceneError && (error.status === 404 || error.status === 405)) {
          document.removeEventListener("visibilitychange", resume);
          setProgress(null);
          return;
        }
        timer = setTimeout(() => void tick(), card ? CARD_POLL_MS : RETRY_MS);
      }
    }
    function stop() {
      request?.abort();
      clearTimeout(timer);
    }
    function resume() {
      stop();
      if (!card || !document.hidden) void tick();
    }
    resume();
    if (card) document.addEventListener("visibilitychange", resume);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", resume);
    };
  }, [scene, scan, stopped, round, card, cardVisible, done]);
  return { progress, refresh };
}
