import { useCallback, useEffect, useState } from "react";
import type { join } from "./room";
import type { usePanels } from "./usePanels";

/** The preference follows this browser. Camera and guide settings belong to the open room. */
export function useRoomTools(
  session: ReturnType<typeof join> | null,
  show: ReturnType<typeof usePanels>["show"],
) {
  const [grid, setGrid] = useState(false);
  const [scale, setScale] = useState(false);
  const [expert, setExpert] = useState(() => localStorage.getItem("places.expert") === "on");
  const toggleExpert = useCallback(() => {
    setExpert(!expert);
    show(expert ? null : "expert");
    if (expert) {
      session?.view.grid(false);
      setScale(false);
      setGrid(false);
    }
    localStorage.setItem("places.expert", expert ? "off" : "on");
  }, [expert, session, show]);
  useEffect(() => {
    function keys(event: KeyboardEvent) {
      if (
        event.code !== "KeyE" ||
        event.repeat ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        (event.target instanceof Element &&
          event.target.closest("input,textarea,select,[contenteditable]")) ||
        document.querySelector("dialog[open]")
      )
        return;
      if (expert && !document.querySelector(".expert")) show("expert");
      else toggleExpert();
    }
    document.addEventListener("keydown", keys);
    return () => document.removeEventListener("keydown", keys);
  }, [toggleExpert, show, expert]);
  return {
    expert,
    toggleExpert,
    grid,
    scale,
    toggleScale: () => setScale(!scale),
    toggleGrid: () => {
      session?.view.grid(!grid);
      setGrid(!grid);
    },
  };
}
