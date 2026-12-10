// The film timeline's tests, in Node. Run from the web workspace (it owns vitest):
//   pnpm --filter @twin/web exec vitest run --root ../../tools/film/timeline
export default {
  test: { environment: "node", include: ["**/*.test.ts"], testTimeout: 60_000 },
};
