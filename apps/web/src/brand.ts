/** Shared marketing identity. Change `name` once to rename both the site and offers. */
const name = "Hexapod";

export const brand = {
  name,
  wordmark: name,
  tokens: {
    paper: "#f5f2e9",
    surface: "#e9eddf",
    ink: "#233e32",
    muted: "#59675b",
    line: "#cbd2c2",
    accent: "#ba4e2b",
    cream: "#fffdf6",
    moss: "#74895c",
    lime: "#d9e5a6",
    heading: 'Georgia, "Times New Roman", serif',
    body: '"Avenir Next", Avenir, "Segoe UI", sans-serif',
    mono: '"SFMono-Regular", Consolas, monospace',
  },
} as const;

export const brandStyles = Object.entries(brand.tokens)
  .map(([key, value]) => `--${key}:${value}`)
  .join(";");
