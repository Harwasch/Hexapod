import type { ReactNode } from "react";
import { CircleUser, Flag, Shield, FileText } from "lucide-react";
import { legalLinks } from "./legal";
import { usePopover } from "./usePopover";

/** The links belong to the site, including when there is no account. */
export function AccountFrame({ place, children }: { place?: string; children?: ReactNode }) {
  const { ref, open, setOpen } = usePopover<HTMLDivElement>();
  return (
    <div ref={ref} className="place-menu account-menu">
      <button aria-label="Account" aria-expanded={open} onClick={() => setOpen(!open)}>
        <CircleUser />
      </button>
      {open && (
        <div className="place-options">
          {children}
          <div className="legal-links">
            {legalLinks(place).map((link) => (
              <a key={link.label} href={link.href} target="_blank" rel="noopener noreferrer">
                {link.label === "Report" ? (
                  <Flag />
                ) : link.label === "Privacy" ? (
                  <Shield />
                ) : (
                  <FileText />
                )}
                {link.label}
              </a>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
