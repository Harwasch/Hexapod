import { useEffect, useLayoutEffect, useRef, type ReactNode } from "react";
import { Bot, MonitorSmartphone } from "lucide-react";
import { robotRun } from "./simulator/robots";
import type { useDeviceSheet } from "./useDeviceSheet";

interface Props {
  sheet: ReturnType<typeof useDeviceSheet>;
  count: number;
}

export function DeviceButton({ sheet, count, simulator }: Props & { simulator: boolean }) {
  const { trigger, label, picking, open, show } = sheet;
  return (
    <button
      ref={trigger}
      className="devices-open"
      aria-label={label + ", " + String(count)}
      aria-haspopup="dialog"
      aria-expanded={open}
      onClick={(event) => show(event.currentTarget)}
    >
      {simulator ? <Bot /> : <MonitorSmartphone />}
      {picking ? { from: "Start", object: "Object", to: "Goal" }[picking] : count}
    </button>
  );
}

/** The same rail stays mounted across sheet, picture and desktop layouts. */
export function DeviceSheet({
  sheet,
  count,
  children,
}: Props & {
  children: ReactNode;
}) {
  const { open, label, opener, trigger, close } = sheet;
  const root = useRef<HTMLDivElement>(null);
  const handle = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const panel = root.current;
    if (!open || !panel) return;
    const siblings = Array.from(panel.parentElement?.children ?? []).filter(
      (node): node is HTMLElement => node instanceof HTMLElement && node !== panel && !node.inert,
    );
    for (const node of siblings) node.inert = true;
    handle.current?.focus({ preventScroll: true });
    if (robotRun.getState().to)
      panel.querySelector(".robot-card")?.scrollIntoView({ block: "nearest" });
    return () => {
      for (const node of siblings) node.inert = false;
    };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const back = opener.current;
    const fallback = trigger.current;
    return () => {
      (back?.getClientRects().length ? back : fallback)?.focus({ preventScroll: true });
    };
  }, [open, opener, trigger]);
  return (
    <div
      className="device-sheet"
      ref={root}
      role={open ? "dialog" : undefined}
      aria-label={open ? label : undefined}
      aria-modal={open || undefined}
      onKeyDown={(event) => {
        if (!open || (event.target instanceof Element && event.target.closest("dialog"))) return;
        if (event.key === "Tab") {
          const controls = Array.from(
            event.currentTarget.querySelectorAll<HTMLElement>(
              "button:enabled, a[href], input:enabled, select:enabled, summary, [tabindex]",
            ),
          ).filter((node) => node.tabIndex >= 0 && node.getClientRects().length);
          const first = controls[0],
            last = controls.at(-1);
          if (
            (event.shiftKey && event.target === first) ||
            (!event.shiftKey && event.target === last)
          ) {
            event.preventDefault();
            (event.shiftKey ? last : first)?.focus();
          }
        }
        if (event.key === "Escape") {
          event.stopPropagation();
          close();
        }
      }}
    >
      {open && (
        <button className="sheet-shade" tabIndex={-1} aria-label="Dismiss" onClick={close} />
      )}
      <aside data-count={count}>
        {open && (
          <button className="sheet-handle" ref={handle} onClick={close} aria-label="Close panel" />
        )}
        {children}
      </aside>
    </div>
  );
}
