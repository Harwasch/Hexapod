/**
 * The places list as last shown, kept for this tab's life: going Back from a place shows it at
 * once, as it was, while a fresh read replaces it. The page is one document (hash routing),
 * so this survives every open and Back; a reload starts empty.
 */
export const remembered: {
  scenes?: unknown[];
  simulated: Set<string>;
  /** Thumbnail object URLs by place and revision, oldest first. */
  covers: Map<string, string>;
  /** Miniatures by place; a null url: the place has no surface to draw. */
  miniatures: Map<string, { version: string; url: string | null }>;
  /** The place last shown, so Back returns to it. */
  current?: string;
} = { simulated: new Set(), covers: new Map(), miniatures: new Map() };

/** Covers kept at most: a few MB of small JPEGs. */
export const COVERS_KEPT = 64;

/** Keep one thumbnail for the tab's life and return its object URL. */
export function rememberCover(key: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  remembered.covers.set(key, url);
  for (const [old, oldUrl] of remembered.covers) {
    if (remembered.covers.size <= COVERS_KEPT) break;
    remembered.covers.delete(old);
    URL.revokeObjectURL(oldUrl);
  }
  return url;
}

/** Test hook: forget the remembered list. */
export function forgetPlaces() {
  remembered.scenes = undefined;
  remembered.simulated = new Set();
  remembered.covers.forEach((url) => URL.revokeObjectURL(url));
  remembered.covers = new Map();
  remembered.miniatures = new Map();
  remembered.current = undefined;
}
