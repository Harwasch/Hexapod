import { matrix, valid } from "../simulator/pose";
import { modelPrefix, type Element } from "../store";

/** Both the box and the live observation are absolute in place coordinates. */
export function objectDelta(model: Element, row?: Element) {
  const live = row?.livePose;
  if (
    !live ||
    row?.source !== "live-object" ||
    row.layer !== "live-objects" ||
    row.id !== "live-object:" + live.key ||
    model.id !== modelPrefix + live.key ||
    model.version !== live.elementVersion ||
    !model.box ||
    model.hidden ||
    model.movable === false ||
    model.hinge ||
    model.layer === "agent/shell"
  )
    return;
  const box = [...live.box.center, ...live.box.rotation];
  if (!valid(row.pose) || !valid(box)) return;
  return matrix(row.pose).multiply(matrix(box).invert());
}

export function liveLabel(row: Element, ms: number) {
  const live = row.livePose;
  if (!live) return;
  // The stage selects the current belief with Infinity. A seek supplies its own clock.
  const now = Number.isFinite(ms) ? ms : Date.now();
  const seconds = Math.max(0, Math.floor((now - Date.parse(live.lastSeen)) / 1000));
  const age =
    seconds < 60
      ? `${seconds}s`
      : seconds < 3600
        ? `${Math.floor(seconds / 60)}m`
        : seconds < 86400
          ? `${Math.floor(seconds / 3600)}h`
          : `${Math.floor(seconds / 86400)}d`;
  const state =
    live.state === "unsure" ? "old" : `${Math.round(100 * live.confidence)}% confidence`;
  return `Live · ${age} ago · ${state}`;
}
