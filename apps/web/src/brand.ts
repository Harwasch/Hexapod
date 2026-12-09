/** Shared marketing identity. Change `name` once to rename both the site and offers. */
const name = "Rangehand";

/**
 * Offer-page world: a dry California hillside in late summer, flagged with survey ribbon.
 * Colours are the material (grass, hay, loam, flag); one family sets every word.
 */
export const brand = {
  name,
  wordmark: name,
  tokens: {
    grass: "#e4c46a",
    hay: "#f2dd9c",
    straw: "#f8ecc6",
    loam: "#2a2217",
    soil: "#5a4626",
    flag: "#ff3d8b",
    sage: "#5e6e3f",
    font: '"Bricolage", "Bricolage Fallback", system-ui, sans-serif',
  },
} as const;

export const brandStyles = Object.entries(brand.tokens)
  .map(([key, value]) => `--${key}:${value}`)
  .join(";");
