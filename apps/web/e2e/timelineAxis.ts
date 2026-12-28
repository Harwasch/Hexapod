import type { Page } from "@playwright/test";

/** Slider steps across the track (scene/timeline/Strip.tsx). */
const STEPS = 1_000_000;

/**
 * Seek the place timeline to a real instant. The slider moves along the recorded stretches only
 * (quiet time takes no room), so the position comes from the track's segments; rounding errs later, never earlier.
 */
export async function seekTo(page: Page, ms: number) {
  const axis = JSON.parse((await page.locator(".track").getAttribute("data-axis")) ?? "[]") as [
    number,
    number,
    number,
    number,
  ][];
  const segment = axis.find(([, t1]) => ms <= t1) ?? axis.at(-1);
  if (!segment) throw Error("No timeline axis");
  const [t0, t1, x0, x1] = segment;
  const x = t1 === t0 ? x0 : x0 + ((ms - t0) / (t1 - t0)) * (x1 - x0);
  await page
    .getByRole("slider", { name: "Time" })
    .fill(String(Math.min(STEPS - 1, Math.ceil(x * STEPS))));
}
