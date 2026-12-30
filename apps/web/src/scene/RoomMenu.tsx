import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Ellipsis, X } from "lucide-react";
import type { useRoomTools } from "./useRoomTools";
import { PlaceActions, PlaceLinks } from "./PlaceMenu";

export function RoomMenu({
  place,
  tools,
  name,
  open,
  show,
  close,
  onDelete,
  improve,
  children,
}: {
  place: string;
  tools: ReturnType<typeof useRoomTools>;
  name: string;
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
          {improve}
          {children}
          <PlaceActions
            onDelete={() => {
              close();
              onDelete();
            }}
          />
          <PlaceLinks place={place} />
        </div>
      </dialog>
    </div>
  );
}
