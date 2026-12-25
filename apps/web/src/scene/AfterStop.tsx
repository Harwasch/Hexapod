import { useEffect, useState } from "react";
import { usePopover } from "./usePopover";
import { ChevronDown, Sparkles } from "lucide-react";
import { Busy, Failed, Spinner } from "./Status";
import {
  current,
  dollars,
  finished,
  improve,
  readImproveOptions,
  type ImproveOption,
  type ScanProgress,
} from "./progress";

/** Focus area sizes, metres around the view's centre. */
const RADII = [1, 2, 4] as const;

/**
 * After Stop the server builds the scan on its own; the status line shows its steps. Once it
 * is ready, one "Make it better" button opens the options the API prices (label, $ range,
 * minutes). Focus area builds around what the view orbits, at a chosen radius.
 */
export function AfterStop({
  scene,
  scan,
  progress,
  centre,
  onStarted,
}: {
  scene: string;
  scan: string;
  progress: ScanProgress | null;
  centre: () => [number, number, number];
  onStarted: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLElement>();
  const [options, setOptions] = useState<ImproveOption[] | null>(null);
  const [area, setArea] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!open) return;
    const request = new AbortController();
    void readImproveOptions(scene, scan, request.signal)
      .then((rows) => {
        if (!request.signal.aborted) setOptions(rows);
      })
      .catch(() => {
        if (!request.signal.aborted) setError(true);
      });
    return () => request.abort();
  }, [open, scene, scan]);
  async function start(option: ImproveOption, radiusM?: number) {
    setBusy(true);
    setError(false);
    try {
      await improve(
        scene,
        scan,
        option.id,
        option.needsFocus ? { center: centre(), radiusM: radiusM ?? RADII[1] } : null,
      );
      setOpen(false);
      setArea(false);
      onStarted();
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  // Only a ready scan improves, and one job at a time.
  if (progress?.step !== "ready" || !finished(current(progress))) return null;
  return (
    <section ref={ref} className="after-stop" aria-label="Improve scan">
      {open && (
        <div className="prices" role="group" aria-label="Make it better">
          {!options && !error && <Busy label="Loading" className="prices-busy" />}
          {options?.map((option) => (
            <div key={option.id} className="price-row">
              <button
                disabled={busy}
                aria-expanded={option.needsFocus ? area : undefined}
                onClick={() => (option.needsFocus ? setArea(!area) : void start(option))}
              >
                {option.label}
                <span>{dollars(option.usd)}</span>
                <span>{String(option.minutes)} min</span>
              </button>
              {option.needsFocus && area && (
                <div className="radii" role="group" aria-label="Radius">
                  {RADII.map((r) => (
                    <button key={r} disabled={busy} onClick={() => void start(option, r)}>
                      {String(r)} m
                    </button>
                  ))}
                </div>
              )}
            </div>
          ))}
          {error && <Failed />}
        </div>
      )}
      <button
        className="primary"
        aria-expanded={open}
        disabled={busy}
        onClick={() => {
          setOpen(!open);
          setArea(false);
          setError(false);
        }}
      >
        {busy ? <Spinner /> : <Sparkles />}
        Make it better
        <ChevronDown />
      </button>
    </section>
  );
}
