import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { robotRun } from "./simulator/robots";

const compact = globalThis.matchMedia?.("(max-width: 1000px)");
function subscribe(change: () => void) {
  compact?.addEventListener("change", change);
  return () => compact?.removeEventListener("change", change);
}

export function useDeviceSheet(first: boolean, simulator: boolean) {
  const mobile = useSyncExternalStore(subscribe, () => compact?.matches ?? false);
  const [open, setOpen] = useState(false);
  // Connecting can finish while a panel is open. The first code lives on the stage.
  if (first && open) setOpen(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const show = (button: HTMLButtonElement) => {
    opener.current = button;
    setOpen(true);
  };
  const close = () => setOpen(false);
  const picking = robotRun((s) =>
    s.phase === "from" || s.phase === "object" || s.phase === "to" ? s.phase : null,
  );
  // Picking a robot destination needs the stage. Return to Run at the last tap.
  useEffect(() => {
    if (!mobile || !simulator) return;
    return robotRun.subscribe((next, previous) => {
      if (next.phase === previous.phase) return;
      if (next.phase === "from" || next.phase === "object" || next.phase === "to") setOpen(false);
      if (previous.phase === "to" && next.to && next.phase === "idle") setOpen(true);
    });
  }, [mobile, simulator]);
  const label = simulator ? "Simulator and devices" : "Devices";
  return { mobile, open: mobile && open, label, opener, trigger, picking, show, close };
}
