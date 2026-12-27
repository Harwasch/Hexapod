import { useState } from "react";
import type { join } from "./room";
import { Failed } from "./Status";
import type { Snapshot } from "./store";

export function useImprovement(scene: Snapshot["scene"], session: ReturnType<typeof join> | null) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const keep = !!scene.keepImproving;
  async function toggle() {
    if (!session) return;
    setBusy(true);
    setFailed(false);
    try {
      await session.setImprovement(!keep);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return {
    keep,
    busy,
    control: (
      <>
        <button role="switch" aria-checked={keep} disabled={busy} onClick={() => void toggle()}>
          Keep improving
          <span />
        </button>
        {failed && <Failed />}
      </>
    ),
  };
}
