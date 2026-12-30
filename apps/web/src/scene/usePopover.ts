import { useEffect, useRef, useState } from "react";

/** Keep the trigger and its panel in normal tab order. */
export function usePopover<T extends HTMLElement>(boundary?: string) {
  const ref = useRef<T>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    function outside(event: Event) {
      const root = boundary ? ref.current?.closest(boundary) : ref.current;
      if (event.target instanceof Node && !root?.contains(event.target)) setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      setOpen(false);
      ref.current?.querySelector<HTMLButtonElement>("button[aria-expanded]")?.focus();
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open, boundary]);
  return { ref, open, setOpen };
}
