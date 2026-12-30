import { Ellipsis, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import { isBrowserSession } from "./api";
import { usePopover } from "./usePopover";

export function PlaceMenu({
  name,
  children,
  onDelete,
}: {
  name?: string;
  children?: ReactNode;
  onDelete: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const scoped = isBrowserSession();
  if (scoped && !children) return null;
  return (
    <div ref={ref} className="place-menu">
      <button
        aria-label={name ? "Options for " + name : "Place menu"}
        title="Place menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Ellipsis />
      </button>
      {open && (
        <div className="place-options">
          {children}
          <PlaceActions
            name={name}
            onDelete={() => {
              setOpen(false);
              onDelete();
            }}
          />
        </div>
      )}
    </div>
  );
}

export function PlaceActions({ name, onDelete }: { name?: string; onDelete: () => void }) {
  if (isBrowserSession()) return null;
  return (
    <>
      {!name && <hr />}
      <button
        className="delete-place"
        aria-label={"Delete " + (name ?? "place")}
        onClick={onDelete}
      >
        <Trash2 />
        Delete
      </button>
    </>
  );
}
