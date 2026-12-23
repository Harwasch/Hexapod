import { useState } from "react";
import type { join } from "./room";
import type { Snapshot } from "./store";

// The build endpoint needs a tier. Keep an unsubmitted choice local to this visit.
export function useImprovement(scene: Snapshot["scene"], session: ReturnType<typeof join> | null) {
  const [draft, setDraft] = useState<{ visit: string; keep: boolean }>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const visit = scene.scanId ?? scene.stoppedAt ?? "";
  const keep = !scene.quality && draft?.visit === visit ? draft.keep : !!scene.keepImproving;
  async function toggle() {
    if (!session) return;
    if (!scene.quality) {
      setDraft({ visit, keep: !keep });
      return;
    }
    setBusy(true);
    setFailed(false);
    try {
      await session.build({ quality: scene.quality, keepImproving: !keep });
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return {
    keep,
    control: scene.stoppedAt && (
      <>
        <button role="switch" aria-checked={keep} disabled={busy} onClick={() => void toggle()}>
          Keep improving
          <span />
        </button>
        {failed && <span role="alert">Retry</span>}
      </>
    ),
  };
}
