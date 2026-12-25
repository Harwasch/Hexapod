/**
 * The places list as last shown, kept for this tab's life: going Back from a place shows it at
 * once, as it was, while a fresh read replaces it. The page is one document (hash routing),
 * so this survives every open and Back; a reload starts empty.
 */
export const remembered: { scenes?: unknown[]; simulated: Set<string> } = {
  simulated: new Set(),
};

/** Test hook: forget the remembered list. */
export function forgetPlaces() {
  remembered.scenes = undefined;
  remembered.simulated = new Set();
}
