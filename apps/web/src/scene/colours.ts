/**
 * Every place has one colour, on the list and once it is open. A place keeps its colour on
 * this device, so deleting or reordering places never repaints the others.
 */
export interface Colour {
  field: string;
  ink: string;
}
const DARK = "#141413";
const LIGHT = "#ffffff";
const FIRST: Colour = { field: "#f0b23c", ink: DARK };
export const COLOURS: readonly Colour[] = [
  FIRST,
  { field: "#2766d8", ink: LIGHT },
  { field: "#1d5a3c", ink: LIGHT },
  { field: "#8e3b2c", ink: LIGHT },
  { field: "#f3aebb", ink: DARK },
  { field: "#57306b", ink: LIGHT },
  { field: "#9ccbe8", ink: DARK },
  { field: "#ec6f3a", ink: DARK },
];
const KEY = "places.colours.v1";

function load(): Record<string, number> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return value && typeof value === "object" ? { ...(value as Record<string, number>) } : {};
  } catch {
    return {};
  }
}

/** Give each new place the least used colour, oldest place first. Forgets deleted places
 * (`known`: the list has loaded, so a place missing from it is gone). */
export function assignColours(places: readonly { id: string; createdAt: string }[], known = true) {
  const old = load();
  const next: Record<string, number> = {};
  const uses = COLOURS.map(() => 0);
  const take = (id: string, index: number) => {
    next[id] = index;
    uses[index] = (uses[index] ?? 0) + 1;
  };
  const fresh: string[] = [];
  for (const { id } of places.toSorted(
    (a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt),
  )) {
    const index = old[id] ?? -1;
    if (COLOURS[index]) take(id, index);
    else fresh.push(id);
  }
  for (const id of fresh) take(id, uses.indexOf(Math.min(...uses)));
  try {
    if (known) localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    // Private browsing: colours last for this read only.
  }
  return (id: string) => COLOURS[next[id] ?? 0] ?? FIRST;
}

/** An open place's colour. A place opened by link, before any list, gets one from its id. */
export function colourOf(id: string): Colour {
  const known = COLOURS[load()[id] ?? -1];
  if (known) return known;
  let sum = 0;
  for (const c of id) sum = (sum * 31 + c.charCodeAt(0)) >>> 0;
  return COLOURS[sum % COLOURS.length] ?? FIRST;
}

/** Fill the page, and the browser's own bars on a phone, with a place's colour. */
export function paint({ field, ink }: Colour = FIRST) {
  const { style } = document.documentElement;
  style.setProperty("--field", field);
  style.setProperty("--ink", ink);
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", field);
}
