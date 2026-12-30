import type { Page } from "@playwright/test";

/** The ruler and its accessible slider use real epoch milliseconds, even in a gap. */
export async function seekTo(page: Page, ms: number) {
  await page.getByRole("slider", { name: "Time", exact: true }).fill(String(Math.round(ms)));
}

export async function timeMenu(page: Page, tab: "rows" | "alerts" | "events") {
  const more = page.getByRole("button", { name: "More time controls" });
  if (await more.isVisible()) await more.click();
  await page
    .getByRole("button", {
      name: tab === "alerts" ? "Tell me when…" : "What the line shows",
      exact: true,
    })
    .click();
  if (tab === "events") await page.getByRole("button", { name: "Events", exact: true }).click();
}
