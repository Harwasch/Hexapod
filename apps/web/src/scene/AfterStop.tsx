import { useState } from "react";
import { usePopover } from "./usePopover";
import { ChevronDown, Sparkles } from "lucide-react";
import { Failed, Spinner } from "./Status";
import type { join } from "./room";
import type { Snapshot } from "./store";

const choices = [
  ["high", "High", "~$1–4"],
  ["max", "Max", "~$4–12"],
] as const;
export function AfterStop({
  scene,
  session,
  keep,
  saving,
}: {
  scene: Snapshot["scene"];
  session: ReturnType<typeof join>;
  keep: boolean;
  saving: boolean;
}) {
  const { ref, open, setOpen } = usePopover<HTMLElement>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  async function build(quality: "high" | "max") {
    setBusy(true);
    setError(false);
    try {
      await session.build({ quality, keepImproving: keep });
      setOpen(false);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  if (!scene.stoppedAt || (scene.quality && scene.quality !== "fast") || scene.upgradeQuality)
    return null;
  return (
    <section ref={ref} className="after-stop" aria-label="Improve scan">
      {open && (
        <div className="prices">
          {choices.map(([key, label, cost]) => (
            <button disabled={busy || saving} key={key} onClick={() => void build(key)}>
              {label}
              <span>{cost}</span>
            </button>
          ))}
          {error && <Failed />}
        </div>
      )}
      <button
        className="primary"
        aria-expanded={open}
        disabled={busy || saving}
        onClick={() => setOpen(!open)}
      >
        {busy ? <Spinner /> : <Sparkles />}
        {busy ? "Building…" : "Make it better"} <span>~$1–12</span>
        <ChevronDown />
      </button>
    </section>
  );
}
