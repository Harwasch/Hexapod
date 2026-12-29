import { memo, useState } from "react";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Box,
  LoaderCircle,
  type LucideIcon,
  RotateCcw,
  ScanLine,
  Sun,
  Turtle,
} from "lucide-react";
import "./ScanGuide.css";

export interface ScanGuideProps {
  recording: boolean;
  /** Relative yaw in degrees, increasing on a right turn. No north reference needed. */
  heading: number | null;
  pitch: number | null;
  turnRate: number;
  placed: number;
  track: "starting" | "good" | "lost";
  tooDark: boolean;
}

const sectors = 24;
const step = 360 / sectors;
const angles = Array.from({ length: sectors }, (_, i) => i * step);

function wrap(degrees: number) {
  return ((degrees % 360) + 360) % 360;
}

// A generous field of view, five adjacent 15° sectors. No dwell, elevation
// targets or requirement to finish a circle. Never interpolate unseen turns.
function footprint(heading: number) {
  const center = wrap(heading) / step;
  let mask = 0;
  for (let i = -2; i <= 2; i++) mask |= 1 << ((center + i + sectors) % sectors);
  return mask;
}

// Only the wrapper rotates on sensor updates. Redraw the dial on new coverage.
const Dial = memo(function Dial({ covered }: { covered: number }) {
  const seen = angles.filter((_, i) => covered & (1 << i)).length;
  return (
    <svg viewBox="0 0 104 104" role="img" aria-label={`${seen} of ${sectors} directions covered`}>
      {angles.map((angle, i) => (
        <path
          key={angle}
          transform={`rotate(${angle} 52 52)`}
          d="M49 4.1 Q52 3.9 55 4.1"
          className={covered & (1 << i) ? "covered" : undefined}
        />
      ))}
    </svg>
  );
});

type View = Pick<ScanGuideProps, "heading" | "pitch">;

function returnCue(last: View, now: View) {
  const yaw =
    last.heading === null || now.heading === null
      ? 0
      : wrap(last.heading - now.heading + 180) - 180;
  const tilt = last.pitch === null || now.pitch === null ? 0 : last.pitch - now.pitch;
  // Inside the dead zone, or without orientation, don't invent a direction.
  if (Math.abs(tilt) > Math.max(15, Math.abs(yaw)))
    return tilt > 0 ? { Icon: ArrowUp, direction: "up" } : { Icon: ArrowDown, direction: "down" };
  if (Math.abs(yaw) > 15)
    return yaw > 0
      ? { Icon: ArrowRight, direction: "right" }
      : { Icon: ArrowLeft, direction: "left" };
  return { Icon: RotateCcw, direction: "" };
}

function Guidance({ heading, pitch, turnRate, placed, track, tooDark }: ScanGuideProps) {
  const [last, setLast] = useState<View>({ heading: null, pitch: null });
  const [covered, setCovered] = useState(0);
  const [fast, setFast] = useState(false);

  // Prototype speed thresholds in degrees/s. A quieter exit avoids flicker.
  const rushing = Math.abs(turnRate) >= (fast ? 35 : 45);
  if (fast !== rushing) setFast(rushing);

  if (track === "good" && !tooDark && !rushing) {
    // Keep only the last usable view, at dial precision, not a sensor history.
    const yaw = heading === null ? null : Math.round(heading / step) * step;
    const tilt = pitch === null ? null : Math.round(pitch / 5) * 5;
    if (last.heading !== yaw || last.pitch !== tilt) setLast({ heading: yaw, pitch: tilt });
    const next = yaw === null ? covered : covered | footprint(yaw);
    if (next !== covered) setCovered(next);
  }

  function cue(): { label: string; Icon: LucideIcon; direction?: string } {
    if (tooDark) return { label: "More light", Icon: Sun };
    if (track === "lost") return { label: "Go back", ...returnCue(last, { heading, pitch }) };
    if (rushing) return { label: "Slower", Icon: Turtle };
    if (track === "starting") return { label: "Starting", Icon: LoaderCircle };
    return { label: "Scanning", Icon: placed > 0 ? Box : ScanLine };
  }
  const { label, Icon, direction } = cue();

  return (
    <div className="scan-guide">
      <div
        className="scan-guide-cue"
        data-warning={tooDark || track === "lost" || rushing || undefined}
      >
        <Icon aria-hidden="true" />
        <span role="status" aria-live="polite" aria-atomic="true">
          {label}
          {direction && <span className="scan-guide-sr"> {direction}</span>}
        </span>
      </div>
      {heading !== null && (
        <div className="scan-guide-ring">
          <div style={{ transform: `rotate(${-heading}deg)` }}>
            <Dial covered={covered} />
          </div>
        </div>
      )}
    </div>
  );
}

/** Mount beside .cap-record inside .cap.walks.
 * The strip it stands in belongs to `.cap.walks`, so the picture keeps its size at the press.
 * Unmounting the active guide clears the dial and return point between takes. */
export function ScanGuide(props: ScanGuideProps) {
  if (!props.recording) return null;
  return (
    <Guidance
      {...props}
      heading={Number.isFinite(props.heading) ? props.heading : null}
      pitch={Number.isFinite(props.pitch) ? props.pitch : null}
    />
  );
}
