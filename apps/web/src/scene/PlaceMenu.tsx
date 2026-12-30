import { Ellipsis, Trash2 } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { isBrowserSession } from "./api";
import { usePopover } from "./usePopover";

/** Keep a real link for navigation, with the same menu on hold, right click and More. */
export function PlaceMenu({
  name,
  children,
  count,
  onDelete,
}: {
  name: string;
  children: ReactNode;
  count?: number | null;
  onDelete: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLLIElement>();
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const held = useRef(false);
  const cancel = () => clearTimeout(timer.current);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (isBrowserSession() && !count) return <li>{children}</li>;
  function show() {
    cancel();
    setOpen(true);
    ref.current
      ?.querySelector<HTMLButtonElement>(".place-menu > button")
      ?.focus({ preventScroll: true });
  }
  return (
    <li
      ref={ref}
      onContextMenu={(event) => {
        if (!(event.target instanceof Element && event.target.closest(".place-link"))) return;
        event.preventDefault();
        show();
      }}
      onPointerDownCapture={(event) => {
        held.current = false;
        if (
          event.pointerType !== "touch" ||
          !(event.target instanceof Element && event.target.closest(".place-link"))
        )
          return;
        timer.current = setTimeout(() => {
          held.current = true;
          show();
        }, 500);
      }}
      onPointerUp={cancel}
      onPointerCancel={cancel}
      onPointerMove={cancel}
      onClickCapture={(event) => {
        if (held.current && event.target instanceof Element && event.target.closest(".place-link"))
          event.preventDefault();
        held.current = false;
      }}
    >
      {children}
      <div className="place-menu">
        <button
          aria-label={"Options for " + name}
          title="Place menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <Ellipsis />
        </button>
        {open && (
          <div className="place-options">
            {count ? (
              <p>
                {count} {count === 1 ? "scan" : "scans"}
              </p>
            ) : null}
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
    </li>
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
