import { Ellipsis, Trash2 } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, type ReactNode } from "react";
import { legalLinks } from "./legal";
import { isBrowserSession } from "./api";
import { usePopover } from "./usePopover";

/** Keep a real link for navigation, with the same menu on hold, right click and More. */
export function PlaceMenu({
  place,
  name,
  children,
  visits,
  count,
  onDelete,
}: {
  place: string;
  name: string;
  children: ReactNode;
  visits?: ReactNode;
  count?: number | null;
  onDelete: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLLIElement>();
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const held = useRef(false);
  const start = useRef<{ x: number; y: number }>(null);
  const cancel = () => {
    clearTimeout(timer.current);
    start.current = null;
  };
  useEffect(() => () => clearTimeout(timer.current), []);
  useLayoutEffect(() => {
    if (!open) return;
    const options = ref.current?.querySelector<HTMLElement>(".place-options");
    const trigger = options?.previousElementSibling;
    if (!options || !trigger) return;
    // Even a narrow card at the left edge has room for the whole policy row.
    const align = () => {
      const right = trigger.getBoundingClientRect().right;
      options.style.right = String(Math.min(0, right - options.offsetWidth - 8)) + "px";
    };
    align();
    window.addEventListener("resize", align);
    return () => window.removeEventListener("resize", align);
  }, [open, ref]);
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
        cancel();
        held.current = false;
        if (
          event.pointerType !== "touch" ||
          !(event.target instanceof Element && event.target.closest(".place-link"))
        )
          return;
        start.current = { x: event.clientX, y: event.clientY };
        timer.current = setTimeout(() => {
          held.current = true;
          show();
        }, 500);
      }}
      onPointerUp={cancel}
      onPointerCancel={cancel}
      onPointerMove={(event) => {
        const point = start.current;
        if (point && Math.hypot(event.clientX - point.x, event.clientY - point.y) > 10) cancel();
      }}
      onClickCapture={(event) => {
        if (held.current && event.target instanceof Element && event.target.closest(".place-link"))
          event.preventDefault();
        held.current = false;
      }}
    >
      <div className="place-card">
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
              <PlaceLinks place={place} />
            </div>
          )}
        </div>
      </div>
      {visits}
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

export function PlaceLinks({ place }: { place: string }) {
  return (
    <nav className="place-links" aria-label="Report and policies">
      {legalLinks(place).map(({ label, href }) => (
        <a key={label} href={href} target="_blank" rel="noopener noreferrer">
          {label}
        </a>
      ))}
    </nav>
  );
}

/** The visitor has no editing actions, but the same place-specific report link. */
export function GuestMenu({ place }: { place: string }) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  return (
    <div ref={ref} className="place-menu guest-menu">
      <button
        className="guest-round"
        aria-label="Place menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Ellipsis />
      </button>
      {open && (
        <div className="place-options">
          <PlaceLinks place={place} />
        </div>
      )}
    </div>
  );
}
