import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { robotRun } from "./simulator/robots";

const compact = globalThis.matchMedia?.(
  "(max-width: 700px), (max-height: 500px) and (max-width: 950px)",
);
function subscribe(change: () => void) {
  compact?.addEventListener("change", change);
  return () => compact?.removeEventListener("change", change);
}

type Panel =
  | "expert"
  | "menu"
  | "timeline"
  | "cameras"
  | "robot"
  | "model"
  | "draw"
  | "scenes"
  | { camera: string };

/** The dock, menu and camera tray all dismiss to the same place. */
export function usePanels(simulator: boolean) {
  const mobile = useSyncExternalStore(subscribe, () => compact?.matches ?? false);
  const [panel, setPanel] = useState<Panel | null>(() =>
    localStorage.getItem("places.expert") === "on" ? "expert" : null,
  );
  const opener = useRef<HTMLElement | null>(null);
  const show = useCallback((next: Panel | null) => {
    if (
      next &&
      document.activeElement instanceof HTMLElement &&
      !document.activeElement.closest("dialog")
    )
      opener.current = document.activeElement;
    setPanel(next);
  }, []);
  const close = useCallback(() => show(null), [show]);
  useEffect(() => {
    if (!panel) return;
    const escape = (event: KeyboardEvent) => {
      if (
        event.key === "Escape" &&
        !event.defaultPrevented &&
        !document.querySelector("dialog[open], .line-menu")
      )
        close();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [panel, close]);
  useEffect(() => {
    if (!panel && opener.current) {
      const fallback =
        document.querySelector<HTMLElement>(".devices-open") ??
        document.querySelector<HTMLElement>(".place-menu > button");
      (opener.current.getClientRects().length ? opener.current : fallback)?.focus({
        preventScroll: true,
      });
      opener.current = null;
    }
  }, [panel]);
  useEffect(() => {
    if (!mobile && panel === "cameras" && !simulator) close();
  }, [mobile, panel, simulator, close]);
  const picking = robotRun((s) =>
    s.phase === "from" || s.phase === "object" || s.phase === "to" ? s.phase : null,
  );
  useEffect(() => {
    if (!simulator) return;
    return robotRun.subscribe((next, previous) => {
      if (next.phase === previous.phase) return;
      if (next.phase === "from" || next.phase === "object" || next.phase === "to") close();
      if (previous.phase === "to" && next.to && next.phase === "idle") show("model");
    });
  }, [simulator, show, close]);
  return { mobile, panel, show, close, picking };
}
