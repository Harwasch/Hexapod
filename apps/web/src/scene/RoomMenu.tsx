import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Ellipsis, X, Grid2X2, Ruler } from "lucide-react";
import { NavigationChoice } from "./NavigationChoice";
import type { useRoomTools } from "./useRoomTools";
import { PlaceActions } from "./PlaceMenu";

export function RoomMenu({
  tools,
  name,
  place,
  open,
  show,
  close,
  onDelete,
  improve,
  children,
}: {
  tools: ReturnType<typeof useRoomTools>;
  name: string;
  place: string;
  open: boolean;
  show: () => void;
  close: () => void;
  onDelete: () => void;
  improve: ReactNode;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const node = dialog.current;
    if (!node || !open) return;
    if (node.showModal) node.showModal();
    else node.open = true;
    return () => {
      if (node.close) node.close();
      else node.open = false;
    };
  }, [open]);
  return (
    <div className="place-menu">
      <button
        className="round"
        aria-label="Place menu"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={show}
      >
        <Ellipsis />
      </button>
      <dialog
        className="room-menu"
        aria-label="Place menu"
        ref={dialog}
        onCancel={close}
        onPointerUp={(event) => {
          if (event.target === dialog.current) close();
        }}
      >
        <div className="menu-body">
          <div className="menu-head">
            <h2>{name}</h2>
            <button className="round" aria-label="Close" onClick={close}>
              <X />
            </button>
          </div>
          <button role="switch" aria-checked={tools.expert} onClick={tools.toggleExpert}>
            Expert
            <span />
          </button>
          {tools.expert ? (
            <div role="group" aria-label="Expert">
              <button role="switch" aria-checked={tools.scale} onClick={tools.toggleScale}>
                <Ruler />
                Scale
                <span />
              </button>
              <button role="switch" aria-checked={tools.grid} onClick={tools.toggleGrid}>
                <Grid2X2 />
                Grid
                <span />
              </button>
              <NavigationChoice />
              {improve}
              <hr />
            </div>
          ) : (
            improve
          )}
          {children}
          <hr />
          <PlaceActions
            place={place}
            onDelete={() => {
              close();
              onDelete();
            }}
          />
        </div>
      </dialog>
    </div>
  );
}
