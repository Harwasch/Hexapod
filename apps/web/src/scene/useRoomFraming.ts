import { useEffect, useRef, useState, type RefObject } from "react";
import { sample } from "./cardFrame";
import { surfaceFrame, TURN, TILT } from "./surfaceFrame";
import { eye, framing, type Framing } from "./framing";
import type { join } from "./room";
import { modelPrefix, type Element } from "./store";

function measure(node: HTMLDivElement, elements: Element[], fill?: number) {
  if (!node.clientHeight || !node.clientWidth) return null;
  const aspect = node.clientWidth / node.clientHeight;
  // A place may have only a committed simulator model.
  const view =
    framing(elements, aspect) ??
    framing(
      elements
        .filter((e) => e.layer === "real" && e.class === "mesh-lod")
        .map((e) => ({ ...e, layer: "mesh" })),
      aspect,
    ) ??
    framing(
      elements.filter((e) => e.id.startsWith(modelPrefix)).map((e) => ({ ...e, layer: "mesh" })),
      aspect,
    );
  if (!view) return null;
  view.distance *= aspect < 1 ? 1.25 / (fill ?? 1) : 1.32;
  return view;
}

/** Follow new scan bounds until the first gesture. Let the stage preserve a chosen orbit. */
export function useRoomFraming(
  host: RefObject<HTMLDivElement | null>,
  session: ReturnType<typeof join> | null,
  mobile: boolean,
) {
  const [moved, setMoved] = useState(false);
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
      if (
        event.target instanceof HTMLInputElement ||
        (event.target instanceof Element && event.target.closest(".mission-question"))
      )
        return;
      if (event.type === "keydown" && !event.defaultPrevented) return;
      if (event instanceof PointerEvent && event.type === "pointermove" && !event.buttons) return;
      if (event.type !== "pointerdown")
        setMoved(!(event instanceof KeyboardEvent && event.key === "Home"));
      manual.current = true;
      cancel();
    };
    const draw = (view: Framing) => {
      last = view;
      session.view.look(eye(view, TURN, TILT), view.target, true);
    };
    const fit = (growing = false) => {
      cancel();
      if (
        manual.current ||
        node.dataset.droneFit ||
        node.closest('.room:is([data-panel="camera"],[data-panel="draw"])') ||
        (!mobile && node.closest('.room[data-sim="true"]'))
      )
        return;
      if (growing && session.state.store.getState().review) return;
      const aspect = node.clientWidth / node.clientHeight;
      if (!aspect || !Number.isFinite(aspect)) return;
      const fill = mobile ? Math.max(0.5, 1 - 32 / node.clientWidth) : undefined;
      const measured = surfaceFrame(sample(session.view.liveSurface()), aspect, fill);
      // Leave the default orbit until the mesh arrives on a landscape screen.
      if (!measured && !mobile && aspect >= 1 && !last) return;
      const view = measured ?? measure(node, session.state.at(Infinity).elements, fill);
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
      setMoved(false);
      manual.current = false;
      session.view.reset();
      fit();
    };
    const gestures = ["viewchange", "pointerdown", "pointermove", "wheel", "keydown"];
    for (const event of gestures) node.addEventListener(event, takeOver, { passive: true });
    let width = 0,
      height = 0;
    const observer = new ResizeObserver(() => {
      if (width === node.clientWidth && height === node.clientHeight) return;
      height = node.clientHeight;
      width = node.clientWidth;
      fit();
    });
    observer.observe(node);
    // Mesh commits can arrive in bursts. Measure at most twice a second.
    let surface = session.view.liveSurface();
    const room = node.closest(".room");
    let simulator = room?.getAttribute("data-sim") === "true";
    const unwatch = session.view.watchFrame(() => {
      const rows = session.view.liveSurface();
      if (manual.current || surface === rows) return;
      const sim = room?.getAttribute("data-sim") === "true";
      const first = !surface.length || simulator !== sim;
      simulator = sim;
      surface = rows;
      if (!rows.length) return;
      // On phones Simulate uses a taller stage. Refit its geometry when the
      // actual triangles replace the placeholder, even at the same size.
      if (first || (sim && mobile)) fit();
      else timer ??= window.setTimeout(() => fit(true), 500);
    });
    const unsubscribe = session.state.store.subscribe((next, prev) => {
      if (
        surface.length > 0 ||
        (!mobile && node.clientWidth >= node.clientHeight) ||
        manual.current ||
        node.dataset.droneFit ||
        timer !== undefined ||
        (next.elements === prev.elements && next.asked === prev.asked)
      )
        return;
      timer = window.setTimeout(() => fit(true), 500);
    });
    return () => {
      cancel();
      unwatch();
      observer.disconnect();
      if (unsubscribe) unsubscribe();
      for (const event of gestures) node.removeEventListener(event, takeOver);
    };
  }, [host, mobile, session]);
  return { moved, reset: () => reset.current?.() };
}
