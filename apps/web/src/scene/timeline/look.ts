import { useCallback, useState } from "react";

const KEY = "twin.timeline.v1";

/** What the line does not show, by lane id or mark row. Kept in this browser. */
export function useHidden() {
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
      return new Set(Array.isArray(saved) ? saved.filter((v) => typeof v === "string") : []);
    } catch {
      return new Set();
    }
  });
  const show = useCallback((id: string, on: boolean) => {
    setHidden((current) => {
      const next = new Set(current);
      if (on) next.delete(id);
      else next.add(id);
      try {
        localStorage.setItem(KEY, JSON.stringify([...next]));
      } catch {
        // Private browsing: the choice lasts for this visit.
      }
      return next;
    });
  }, []);
  return [hidden, show] as const;
}
