import type { Event } from "../store";

/** A row of marks once the line is open: people, changes, one alert, or all alerts together. */
export type Row = "people" | "changes" | "alerts" | `alert:${string}`;
export interface Mark {
  id: string;
  t: number;
  row: Row;
  icon: "person" | "pet" | "moved" | "added" | "removed" | "changed" | "alert" | "other";
  text: string;
  sensorId: string | null;
  /** The owner's alert this is a hit of. */
  alert: string | null;
}
export interface RowInfo {
  id: Row;
  name: string;
  icon: Mark["icon"];
}

const PEOPLE_ROW: RowInfo = { id: "people", name: "People and pets", icon: "person" };
const CHANGES_ROW: RowInfo = { id: "changes", name: "Changes", icon: "changed" };
/** More alerts than this share one row, or the opened line would cover the model. */
const ALERT_ROWS = 3;

/** The rows that have something to show, alerts first. */
export function rowsOf(marks: Mark[], alerts: { id: string; text: string }[]): RowInfo[] {
  const seen = alerts.filter((a) => marks.some((m) => m.alert === a.id));
  return [
    ...(seen.length > ALERT_ROWS
      ? [{ id: "alerts", name: "Alerts", icon: "alert" } as const]
      : seen.map((a) => ({ id: `alert:${a.id}`, name: a.text, icon: "alert" }) as const)),
    ...[PEOPLE_ROW, CHANGES_ROW].filter((r) => marks.some((m) => m.row === r.id)),
  ];
}
export const inRow = (mark: Mark, row: Row) =>
  row === "alerts" ? mark.alert !== null : mark.row === row;

/** Bookkeeping between a phone and the server, nothing a person did or could see. */
const HIDDEN = new Set(["relocalized"]);
const WORDS: Record<string, string> = { lost: "left", departed: "removed", arrived: "added" };
const PEOPLE = new Set(["entered", "left", "occluded"]);

/** The event as a mark on the line, or null for one that says nothing to a person. */
export function mark(event: Event): Mark | null {
  const t = Date.parse(event.time);
  if (HIDDEN.has(event.kind) || !Number.isFinite(t)) return null;
  const word = WORDS[event.kind] ?? event.kind;
  const { label, evidenceRefs, alertId } = event.payload;
  const name = typeof label === "string" ? label : "";
  if (event.kind === "alert")
    return typeof alertId === "string"
      ? {
          id: event.id,
          t,
          row: `alert:${alertId}`,
          icon: "alert",
          text: name,
          sensorId: event.sensorId ?? null,
          alert: alertId,
        }
      : null;
  const row = PEOPLE.has(word) ? "people" : "changes";
  const text = (name ? name + " " : "") + word;
  // A camera's own events name it in their evidence: "<sensor>:<ms>".
  const first: unknown = Array.isArray(evidenceRefs) ? evidenceRefs[0] : undefined;
  return {
    id: event.id,
    t,
    row,
    icon:
      row === "people"
        ? name === "pet"
          ? "pet"
          : "person"
        : word === "moved" || word === "added" || word === "removed" || word === "changed"
          ? word
          : "other",
    text: text.charAt(0).toUpperCase() + text.slice(1),
    sensorId: event.sensorId ?? (typeof first === "string" ? (first.split(":")[0] ?? null) : null),
    alert: null,
  };
}

export interface Placed {
  mark: Mark;
  /** Pixels along the line. */
  x: number;
  /** Set on every mark of a stack; the same for all of it. */
  stack: string;
  fanned: boolean;
  /** Under the four a stack shows. */
  buried: boolean;
}
export interface Fan {
  x: number;
  width: number;
}
/** What a stack shows of itself while it is closed. */
const SHOWN = 4;

/**
 * Marks of one row, left to right. Marks that would cover each other stand together like a deck
 * of cards, each showing an edge; the stack named `open` is laid out side by side.
 */
export function place(
  marks: { mark: Mark; x: number }[],
  size: number,
  width: number,
  open: string,
): { placed: Placed[]; fan: Fan | null } {
  const groups: { at: { mark: Mark; x: number }[]; end: number }[] = [];
  for (const m of [...marks].sort((a, b) => a.x - b.x)) {
    const g = groups.at(-1);
    const first = g?.at[0];
    const last = g?.at.at(-1);
    if (
      g &&
      first &&
      last &&
      ((m.x - last.x < size * 0.72 && m.x - first.x < size * 1.5) || m.x - g.end < size * 0.62)
    )
      g.at.push(m);
    else groups.push({ at: [m], end: 0 });
    const now = groups[groups.length - 1];
    if (now) {
      const a = now.at[0]?.x ?? 0;
      now.end = (a + m.x) / 2 + Math.min(26, (now.at.length - 1) * 12) / 2;
    }
  }
  let fan: Fan | null = null;
  const placed = groups.flatMap(({ at }) => {
    const n = at.length;
    const a = at[0]?.x ?? 0;
    const b = at[n - 1]?.x ?? 0;
    const stack = n > 1 ? (at[0]?.mark.id ?? "") + "+" + String(n) : "";
    const fanned = stack !== "" && stack === open;
    const step = fanned
      ? Math.min(27, width / n)
      : n > 1
        ? Math.min(n === 2 ? 13 : n === 3 ? 9 : 5, Math.max(5, (b - a) / (n - 1)))
        : 0;
    const shown = fanned ? n : Math.min(n, SHOWN);
    const half = ((shown - 1) * step) / 2 + size / 2;
    const x = Math.min(Math.max((a + b) / 2, half - 14), Math.max(half - 14, width + 14 - half));
    if (fanned) fan = { x, width: (n - 1) * step + size + 12 };
    return at.map(({ mark }, i): Placed => {
      const slot = Math.max(0, i - (n - shown));
      return {
        mark,
        x: x + (slot - (shown - 1) / 2) * step,
        stack,
        fanned,
        buried: i < n - shown,
      };
    });
  });
  return { placed, fan };
}
