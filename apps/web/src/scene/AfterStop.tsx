import { useEffect, useState, type ReactNode } from "react";
import { SceneError } from "./api";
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
 * is ready, one "Improve" button opens the options the API prices (label, $ range,
 * minutes). Focus area builds around what the view orbits, at a chosen radius.
 */
export function AfterStop({
  inline = false,
  scene,
  keep,
  scan,
  progress,
  centre,
  onStarted,
}: {
  inline?: boolean;
  scene: string;
  keep: ReactNode;
  scan?: string | null;
  progress: ScanProgress | null;
  centre: () => [number, number, number];
  onStarted: () => void;
}) {
  const { ref, open: expanded, setOpen } = usePopover<HTMLElement>();
  const open = inline || expanded;
  const [options, setOptions] = useState<ImproveOption[] | null>(null);
  const [area, setArea] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const ready = progress?.step === "ready" && finished(current(progress));
  useEffect(() => {
    if (!open || !scan || !ready) return;
    const request = new AbortController();
    void readImproveOptions(scene, scan, request.signal)
      .then((rows) => {
        if (!request.signal.aborted) setOptions(rows);
      })
      .catch((reason: unknown) => {
        if (request.signal.aborted) return;
        if (reason instanceof SceneError && [404, 405].includes(reason.status)) setOptions([]);
        else setError(true);
      });
    return () => request.abort();
  }, [open, scene, scan, ready]);
  async function start(option: ImproveOption, radiusM?: number) {
    if (!scan || !ready) return;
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

  return (
    <section ref={ref} className="after-stop" aria-label="Improve scan">
      {!inline && (
        <button
          className="primary"
          aria-expanded={open}
          disabled={busy}
          onClick={() => {
            setOptions(null);
            setOpen(!open);
            setArea(false);
            setError(false);
          }}
        >
          {busy ? <Spinner /> : <Sparkles />}
          Improve
          <ChevronDown />
        </button>
      )}
      {open && keep}
      {open && ready && (
        <div className="prices" role="group" aria-label="Improve">
          {!options && !error && <Busy label="Loading" className="prices-busy" />}
          {options?.map((option) => (
            <div key={option.id} className="price-row">
              <button
                disabled={busy}
                aria-expanded={option.needsFocus ? area : undefined}
                onClick={() => (option.needsFocus ? setArea(!area) : void start(option))}
              >
                {option.id === "area" ? "Improve an area" : option.label}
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
    </section>
  );
}
