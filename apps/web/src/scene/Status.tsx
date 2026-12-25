import type { ReactNode } from "react";
import { LoaderCircle, RotateCw, WifiOff } from "lucide-react";

/**
 * The scene app's async states, one look everywhere: a spinner while something loads, the
 * offline icon (with a retry when one helps) when it cannot, never a blank panel or raw text.
 */
export function Busy({ label = "Loading", className = "scene-status" }) {
  return (
    <div role="status" aria-label={label} title={label} className={className + " state-busy"}>
      <LoaderCircle className="spin" aria-hidden />
    </div>
  );
}

export function Offline({
  onRetry,
  className = "scene-status",
  children,
}: {
  onRetry?: () => void;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div role="status" className={className + " state-offline"}>
      <WifiOff aria-label="Offline" />
      {children}
      {onRetry && (
        <button onClick={onRetry}>
          <RotateCw aria-hidden />
          Reconnect
        </button>
      )}
    </div>
  );
}
