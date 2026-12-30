import { Ellipsis, Flag, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import { isBrowserSession } from "./api";
import { usePopover } from "./usePopover";
import { legalLinks } from "./legal";

export function PlaceMenu({
  name,
  place,
  children,
  onDelete,
}: {
  name?: string;
  /** The place's id, for a report about it. */
  place?: string;
  children?: ReactNode;
  onDelete: () => void;
}) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  const scoped = isBrowserSession();
  const links = legalLinks(place);
  if (scoped && !children && !links.length) return null;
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
            place={place}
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

export function PlaceActions({
  place,
  name,
  onDelete,
}: {
  place?: string;
  name?: string;
  onDelete: () => void;
}) {
  const scoped = isBrowserSession();
  const links = legalLinks(place);
  return (
    <>
      {!scoped && (
        <button
          className="delete-place"
          aria-label={"Delete " + (name ?? "place")}
          onClick={onDelete}
        >
          <Trash2 />
          Delete
        </button>
      )}
      {links.length > 0 && (
        <div className="legal-links">
          {links.map((link) => (
            <a key={link.label} href={link.href} target="_blank" rel="noopener noreferrer">
              {link.label === "Report" && <Flag />}
              {link.label}
            </a>
          ))}
        </div>
      )}
    </>
  );
}
