import type { Event } from "../store";

/** Alert ids keep each rule individually filterable within Alerts. */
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
