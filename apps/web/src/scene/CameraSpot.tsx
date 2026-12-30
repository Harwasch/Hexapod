import { useEffect, useRef, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Group, Vector3 } from "three";
import type { join } from "./room";

/** Project a known mount on the same frames as the scene. Never derive a
 * camera position from its order in the roster or its last video frame. */
export function CameraSpot({
  session,
  pose,
  tile,
  name,
  enlarge,
}: {
  session: ReturnType<typeof join>;
  pose: number[];
  tile: RefObject<HTMLElement | null>;
  name: string;
  enlarge: () => void;
}) {
  const spot = useRef<HTMLButtonElement>(null);
  const line = useRef<SVGLineElement>(null);
  const [x, y, z] = pose;
  useEffect(() => {
    const button = spot.current,
      wire = line.current,
      card = tile.current;
    if (!button || !wire || !card) return;
    const { remove } = session.view.attach(({ camera, renderer, invalidate }) => {
      const canvas = renderer.domElement;
      const point = new Vector3();
      const previous = new Vector3(NaN, NaN, NaN);
      const update = () => {
        point.set(x ?? 0, y ?? 0, z ?? 0).project(camera);
        if (previous.equals(point)) return;
        previous.copy(point);
        button.hidden = Math.max(Math.abs(point.x), Math.abs(point.y), Math.abs(point.z)) > 1;
        wire.style.display = "none";
        if (button.hidden) return;
        const rect = canvas.getBoundingClientRect();
        const left = rect.left + ((point.x + 1) * rect.width) / 2,
          top = rect.top + ((1 - point.y) * rect.height) / 2;
        button.style.transform = "translate(" + String(left) + "px," + String(top) + "px)";
        const box = card.getBoundingClientRect();
        const rail = card.closest(".device-sheet")?.getBoundingClientRect();
        const mid = box.top + box.height / 2;
        if (
          !box.width ||
          !rail ||
          mid < rail.top ||
          mid > rail.bottom ||
          box.left < rail.left ||
          box.right > rail.right
        )
          return;
        wire.setAttribute("x1", String(left));
        wire.setAttribute("y1", String(top));
        const row = box.top >= rect.bottom;
        wire.setAttribute("x2", String(row ? box.left + box.width / 2 : box.left));
        wire.setAttribute("y2", String(row ? box.top : mid));
        wire.style.display = "";
      };
      const refresh = () => {
        previous.x = NaN;
        invalidate();
      };
      const focus = () => {
        wire.style.visibility =
          card.matches(":hover, :focus-within, [data-expanded=true]") ||
          button.matches(":hover, :focus")
            ? "visible"
            : "hidden";
      };
      const targets = [card, button];
      const events = ["pointerenter", "pointerleave", "focusin", "focusout"];
      for (const el of targets) for (const type of events) el.addEventListener(type, focus);
      focus();
      const resize = new ResizeObserver(refresh);
      resize.observe(canvas);
      resize.observe(card);
      const rail = card.closest(".device-sheet");
      rail?.addEventListener("scroll", refresh);
      return {
        group: new Group(),
        frame: update,
        dispose() {
          for (const el of targets) for (const type of events) el.removeEventListener(type, focus);
          resize.disconnect();
          rail?.removeEventListener("scroll", refresh);
        },
      };
    });
    return remove;
  }, [x, y, z, session, tile]);
  return createPortal(
    <div className="camera-spot">
      <svg aria-hidden="true">
        <line ref={line} />
      </svg>
      <button ref={spot} aria-label={"Open camera " + name} onClick={enlarge} hidden />
    </div>,
    document.body,
  );
}
