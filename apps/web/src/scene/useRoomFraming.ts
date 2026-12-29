import { useCallback, useEffect, type RefObject } from "react";
import { eye, framing } from "./framing";
import type { join } from "./room";
import { modelPrefix } from "./store";

/** Fit the measured scan on entry, rotation and Reset. Never chase the user during an orbit. */
export function useRoomFraming(
  host: RefObject<HTMLDivElement | null>,
  session: ReturnType<typeof join> | null,
  mobile: boolean,
) {
  const fit = useCallback(() => {
    const node = host.current;
    if (!session || !node || !mobile || !node.clientHeight) return;
    const { elements } = session.state.store.getState();
    const aspect = node.clientWidth / node.clientHeight;
    // A place may have only a committed simulator model.
    const bounds =
      framing(elements, aspect) ??
      framing(
        elements.filter((e) => e.id.startsWith(modelPrefix)).map((e) => ({ ...e, layer: "mesh" })),
        aspect,
      );
    if (!bounds) return;
    // Keep room around the longest dimension for the floating controls.
    const view = { ...bounds, distance: bounds.distance * (aspect < 1 ? 1.32 : 1.55) };
    // Aim half a toolbar lower so the room sits above the switch. Convert pixels
    // to metres at the orbit target using the stage's vertical field of view.
    const toolbar = node.parentElement?.querySelector(".room-controls")?.clientHeight ?? 0;
    const halfFov = (22 * Math.PI) / 180;
    view.target[1] -= (toolbar * Math.tan(halfFov) * view.distance) / node.clientHeight;
    session.view.look(eye(view, 0.55, 0.5), view.target);
  }, [host, session, mobile]);
  useEffect(() => {
    const node = host.current;
    if (!session || !mobile || !node) return;
    let width = 0;
    const observer = new ResizeObserver(() => {
      if (width === node.clientWidth) return;
      width = node.clientWidth;
      fit();
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [fit, host, mobile, session]);
  return () => {
    session?.view.reset();
    fit();
  };
}
