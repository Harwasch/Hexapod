import { useSyncExternalStore } from "react";
import type { stage } from "./stage";
export function ScaleBar({ view }: { view: ReturnType<typeof stage> }) {
  const scale = useSyncExternalStore(view.watchScale, view.scale);
  return scale ? (
    <div className="scale" title="Scale at orbit target">
      <span style={{ width: scale.width }} />
      {scale.label}
    </div>
  ) : null;
}
