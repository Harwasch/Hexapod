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
export function usePanels(simulator: boolean, expert: boolean, disableExpert: () => void) {
  const mobile = useSyncExternalStore(subscribe, () => compact?.matches ?? false);
  const [front, setPanel] = useState<Panel | null>(() => (expert ? "expert" : null));
  // A desktop dock lives behind temporary panels. A phone sheet has to be opened explicitly.
  const panel = front ?? (expert && !mobile ? "expert" : null);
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
  const dismiss = useCallback(() => {
    if (panel === "expert" && !mobile) disableExpert();
    close();
  }, [panel, mobile, disableExpert, close]);
  useEffect(() => {
    if (!panel) return;
    const escape = (event: KeyboardEvent) => {
      if (
        event.key === "Escape" &&
        !event.defaultPrevented &&
        !(
          panel === "expert" &&
          event.target instanceof Element &&
          event.target.closest("input, textarea, select, [contenteditable]")
        ) &&
        !document.querySelector("dialog[open], .line-menu")
      )
        dismiss();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [panel, dismiss]);
  useEffect(() => {
    if (!front && opener.current) {
      const fallback =
        document.querySelector<HTMLElement>(".devices-open") ??
        document.querySelector<HTMLElement>(".place-menu > button");
      (opener.current.getClientRects().length ? opener.current : fallback)?.focus({
        preventScroll: true,
      });
      opener.current = null;
    }
  }, [front]);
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
  return { mobile, panel, show, close, dismiss, picking };
}
