import { useEffect, useRef, type RefObject } from "react";
import { eye, framing, type Framing } from "./framing";
import type { join } from "./room";
import { modelPrefix, type Element } from "./store";

function measure(node: HTMLDivElement, elements: Element[]) {
  if (!node.clientHeight || !node.clientWidth) return null;
  const aspect = node.clientWidth / node.clientHeight;
  // A place may have only a committed simulator model.
  const view =
    framing(elements, aspect) ??
    framing(
      elements.filter((e) => e.id.startsWith(modelPrefix)).map((e) => ({ ...e, layer: "mesh" })),
      aspect,
    );
  if (!view) return null;
  view.distance *= aspect < 1 ? 1.32 : 1.55;
  // Aim half a toolbar lower so the room sits above the switch. Convert pixels
  // to metres at the orbit target using the stage's vertical field of view.
  const toolbar = node.parentElement?.querySelector(".room-controls")?.clientHeight ?? 0;
  const halfFov = (22 * Math.PI) / 180;
  view.target[1] -= (toolbar * Math.tan(halfFov) * view.distance) / node.clientHeight;
  return view;
}

/** Follow new scan bounds until the first gesture. Let the stage preserve a chosen orbit. */
export function useRoomFraming(
  host: RefObject<HTMLDivElement | null>,
  session: ReturnType<typeof join> | null,
  mobile: boolean,
) {
  const manual = useRef(false);
  const reset = useRef<() => void>(undefined);
  useEffect(() => {
    const node = host.current;
    if (!session || !node) return;
    let last: Framing | null = null;
    let timer: number | undefined;
    let animation = 0;
    const cancel = () => {
      window.clearTimeout(timer);
      timer = undefined;
      cancelAnimationFrame(animation);
    };
    const takeOver = (event: Event) => {
      if (event.type === "keydown" && !event.defaultPrevented) return;
      manual.current = true;
      cancel();
    };
    const draw = (view: Framing) => {
      last = view;
      session.view.look(eye(view, 0.55, 0.5), view.target);
    };
    const fit = (growing = false) => {
      cancel();
      if (!mobile || manual.current) return;
      if (growing && session.state.store.getState().review) return;
      const { elements } = session.state.at(Infinity);
      const view = measure(node, elements);
      if (!view) return;
      const from = last;
      if (!growing || !from) return draw(view);
      // New phone poses shouldn't spin the room or zoom back in between chunks.
      view.azimuth = from.azimuth;
      view.distance = Math.max(view.distance, from.distance);
      if (view.distance === from.distance && view.target.every((v, i) => v === from.target[i]))
        return;
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) return draw(view);
      const start = performance.now();
      const step = (now: number) => {
        const t = Math.min(1, (now - start) / 300);
        const mix = (a: number, b: number) => a + (b - a) * t * (2 - t);
        draw({
          ...view,
          distance: mix(from.distance, view.distance),
          target: from.target.map((v, i) => mix(v, view.target[i] ?? v)) as Framing["target"],
        });
        if (t < 1) animation = requestAnimationFrame(step);
      };
      animation = requestAnimationFrame(step);
    };
    reset.current = () => {
      manual.current = false;
      session.view.reset();
      fit();
    };
    const gestures = ["pointerdown", "wheel", "keydown"];
    for (const event of gestures) node.addEventListener(event, takeOver, { passive: true });
    let width = 0;
    const observer = new ResizeObserver(() => {
      if (width === node.clientWidth) return;
      width = node.clientWidth;
      fit();
    });
    if (mobile) observer.observe(node);
    // Mesh commits can arrive in bursts. Measure at most twice a second.
    const unsubscribe =
      mobile &&
      session.state.store.subscribe((next, prev) => {
        // A first camera can reveal a different room with the very same rows.
        if (next.preferPlace !== prev.preferPlace) return fit();
        if (manual.current || timer !== undefined || next.elements === prev.elements) return;
        timer = window.setTimeout(() => fit(true), 500);
      });
    return () => {
      cancel();
      observer.disconnect();
      if (unsubscribe) unsubscribe();
      for (const event of gestures) node.removeEventListener(event, takeOver);
    };
  }, [host, mobile, session]);
  return () => reset.current?.();
}
