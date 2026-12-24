import { useState } from "react";
import { Check, Cloud, Gauge, ScanLine, Smartphone } from "lucide-react";
import type { components } from "@twin/contracts";
import type { join, Sensor } from "./room";
import "./observe.css";

type Build = components["schemas"]["ScanBuild"];
type Scene = components["schemas"]["SceneRead"];
const choices = [
  ["fast", "Fast", "Free", Smartphone],
  ["high", "High", "~$1–4", Cloud],
  ["max", "Max", "~$4–12", Gauge],
] as const;

export function Quality({
  scene,
  session,
  simulated,
}: {
  scene: Scene;
  simulated: boolean;
  session: ReturnType<typeof join>;
}) {
  const [quality, select] = useState<Build["quality"]>("fast");
  const [improve, setImprove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  async function build(value: Build) {
    setBusy(true);
    setFailed(false);
    try {
      await session.build(value);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  if (!scene.stoppedAt) return null;
  const selected = scene.quality;
  const keep = selected ? !!scene.keepImproving : improve;
  return (
    <section className={selected ? "quality built" : "quality"} aria-label="Quality">
      {selected ? (
        <div className="built-title">
          <ScanLine />
          {selected}
          {selected !== "fast" && !scene.buildJobId && !simulated && <small>Uploading</small>}
        </div>
      ) : (
        <>
          <h2>Quality</h2>
          <div className="choices">
            {choices.map(([key, label, cost, Icon]) => (
              <label key={key}>
                <input
                  type="radio"
                  name="quality"
                  value={key}
                  checked={key === quality}
                  onChange={() => select(key)}
                  disabled={busy}
                />
                <span>{quality === key && <Check />}</span>
                {label}
                <Icon />
                <em>{cost}</em>
              </label>
            ))}
          </div>
        </>
      )}
      <button
        className="improve"
        type="button"
        role="switch"
        disabled={busy}
        aria-checked={keep}
        onClick={() =>
          selected ? void build({ quality: selected, keepImproving: !keep }) : setImprove(!keep)
        }
      >
        Keep improving <span />
      </button>
      {!selected && (
        <button
          className="build"
          type="button"
          disabled={busy}
          onClick={() => void build({ quality, keepImproving: improve })}
        >
          {busy ? "Building…" : "Build"}
        </button>
      )}
      {failed && <span role="alert">Retry</span>}
    </section>
  );
}

export function Registration({ sensor }: { sensor: Sensor }) {
  const cal = sensor.calibration;
  const state = cal?.registration ?? (cal ? "registered" : "pending");
  return (
    <div className="registration" data-registration={state}>
      <i />
      {state}
      {sensor.bridge && cal && <span>{Math.round(cal.quality * 100)}%</span>}
      {cal?.residualPx != null && <span>{cal.residualPx.toFixed(2)} px</span>}
    </div>
  );
}
