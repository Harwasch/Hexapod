import type { Event } from "../store";

/**
 * The `scene-placed` events (app/services/place_graph.py, `commit`) not seen before. They
 * reach the viewer as the worker's `state` delta on the room's data channel, or in the
 * next snapshot when a poll finds the head moved on. `seen` is updated in place.
 */
export function placedSince(events: readonly Event[], seen: Set<string>) {
  const out: Event[] = [];
  for (const event of events) {
    if (seen.has(event.id)) continue;
    seen.add(event.id);
    if (event.kind === "scene-placed") out.push(event);
  }
  return out;
}
