import { useLayoutEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { robotRun } from "./simulator/robots";
import type { usePanels } from "./usePanels";

/** Keep each player attached across rotation, enlargement and replay. */
export function DeviceSheet({
  sheet,
  count,
  first,
  simulator,
  children,
}: {
  sheet: ReturnType<typeof usePanels>;
  count: number;
  first: boolean;
  simulator: boolean;
  children: ReactNode;
}) {
  const { panel, mobile, close } = sheet;
  const detail = panel !== null && typeof panel === "object";
  const model = panel === "model" || panel === "robot";
  const tray = panel === "cameras";
  const open = detail || model || tray;
  const panelRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!open) return;
    const node = panelRef.current;
    node?.querySelector<HTMLButtonElement>(".sheet-handle")?.focus({ preventScroll: true });
    if (panel === "robot" || (model && robotRun.getState().to))
      node?.querySelector(".robot-card")?.scrollIntoView({ block: "nearest" });
  }, [open, model, detail, panel]);
  const visible = open || (!simulator && !first && !mobile);
  // The phone tray is modal. Back, the shade and Escape return to the dock.
  useLayoutEffect(() => {
    if (!tray) return;
    const panel = panelRef.current;
    const siblings = Array.from(panel?.parentElement?.children ?? []).filter(
      (node): node is HTMLElement =>
        node instanceof HTMLElement &&
        node !== panel &&
        !node.matches(".room-head,.sheet-shade") &&
        !node.inert,
    );
    siblings.forEach((node) => (node.inert = true));
    return () => siblings.forEach((node) => (node.inert = false));
  }, [tray]);
  return (
    <>
      {tray && (
        <button className="sheet-shade" tabIndex={-1} aria-label="Dismiss" onClick={close} />
      )}
      <div
        className="device-sheet"
        ref={panelRef}
        hidden={!visible}
        data-count={count}
        data-mode={detail ? "detail" : model ? "model" : tray ? "tray" : "tiles"}
        aria-modal={tray || undefined}
        onKeyDown={(event) => {
          if (!tray || event.key !== "Tab") return;
          const buttons = Array.from(event.currentTarget.querySelectorAll("button")).filter(
            (node) => node.getClientRects().length && !node.disabled,
          );
          const first = buttons[0],
            last = buttons.at(-1);
          if (event.shiftKey ? event.target === first : event.target === last) {
            event.preventDefault();
            (event.shiftKey ? last : first)?.focus();
          }
        }}
        role={open ? "dialog" : "complementary"}
        aria-label={model ? "Model and robot" : detail ? "Camera" : "Cameras"}
      >
        {open && (
          <button className="sheet-handle" onClick={close} aria-label="Close panel">
            {!tray && <X />}
          </button>
        )}
        {children}
      </div>
    </>
  );
}
