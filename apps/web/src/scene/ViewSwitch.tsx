import { Box, Video } from "lucide-react";
import type { ReactNode } from "react";
import type { usePanels } from "./usePanels";

export function ViewSwitch({
  sheet,
  simulator,
  toggle,
  live,
  date,
  count,
  fresh,
  children,
}: {
  sheet: ReturnType<typeof usePanels>;
  simulator: boolean;
  toggle: () => void;
  live: boolean;
  date?: string | null;
  count: number;
  fresh?: number;
  children?: ReactNode;
}) {
  const { mobile, show, panel } = sheet;
  const label = live
    ? "Live"
    : date
      ? new Date(date).toLocaleDateString(undefined, { month: "short", day: "numeric" })
      : "Place";
  const back = (
    <button
      className="return-place"
      aria-label={simulator ? "Return to place" : label}
      data-layer="Photo"
      aria-pressed={!simulator}
      onClick={simulator ? toggle : () => show("timeline")}
    >
      {live && <i className="live-dot pulse" />}
      {label}
    </button>
  );
  return (
    <nav
      aria-label="View"
      className="room-controls"
      hidden={
        mobile &&
        (panel === "timeline" ||
          panel === "cameras" ||
          (typeof panel === "object" && panel !== null))
      }
    >
      {mobile
        ? !simulator &&
          (count > 0 || children) && (
            <button
              className="devices-open"
              aria-haspopup="dialog"
              aria-label={
                "Cameras, " +
                String(count) +
                (count > 1 && fresh !== undefined ? ", " + String(fresh) + " live" : "")
              }
              onClick={(event) => {
                event.currentTarget.focus();
                show("cameras");
              }}
            >
              <Video />
              Cameras
            </button>
          )
        : back}
      {children}
      {mobile && simulator
        ? back
        : !simulator && (
            <button data-layer="Agent model" onClick={toggle}>
              <Box />
              Simulate
            </button>
          )}
    </nav>
  );
}
