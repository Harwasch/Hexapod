import { useCallback, useEffect, useState } from "react";
import type { join } from "./room";
import { usePanels } from "./usePanels";

/** The preference follows this browser. Camera and guide settings belong to the open room. */
export function useRoomTools(
  session: ReturnType<typeof join> | null,
  simulator: boolean,
  resetLayers: () => void,
) {
  const [grid, setGrid] = useState(false);
  const [scale, setScale] = useState(false);
  const [expert, setExpert] = useState(() => localStorage.getItem("places.expert") === "on");
  const disableExpert = useCallback(() => {
    setExpert(false);
    localStorage.setItem("places.expert", "off");
    session?.view.grid(false);
    setScale(false);
    setGrid(false);
    resetLayers();
  }, [session, resetLayers]);
  const sheet = usePanels(simulator, expert, disableExpert);
  const { show } = sheet;
  const toggleExpert = useCallback(() => {
    if (expert) disableExpert();
    else {
      setExpert(true);
      localStorage.setItem("places.expert", "on");
    }
    show(expert ? null : "expert");
  }, [expert, disableExpert, show]);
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
    sheet,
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
