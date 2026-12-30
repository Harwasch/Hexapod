import { useEffect } from "react";
import { markVisit } from "./follow";
import type { Snapshot } from "./store";
export function LiveDot({
  scene,
  active,
  online,
  history,
}: {
  scene: Snapshot["scene"];
  active: boolean;
  online: boolean;
  history: boolean;
}) {
  useEffect(() => {
    if (scene.scanId && !scene.stoppedAt) markVisit(scene.id, scene.scanId);
  }, [scene.id, scene.scanId, scene.stoppedAt]);
  if (history || !online || !active) return null;
  return <i role="img" aria-label="Live" title="Live" className="live-dot pulse" />;
}
