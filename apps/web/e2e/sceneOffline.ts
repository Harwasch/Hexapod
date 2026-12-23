import { expect, type Page } from "@playwright/test";

/** Exercise the viewer's cold-room retries without waiting a minute per failed join. */
export async function trackRoomRetries(page: Page) {
  await page.clock.install();
  let grants = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.endsWith("/token")) grants++;
  });
  return async () => {
    const reconnect = page.getByRole("button", { name: "Reconnect" });
    // Each failed HTTP response schedules the next delay (1, 2, 4, 8, 16, 32 seconds).
    await expect
      .poll(
        async () => {
          await page.clock.fastForward(32_000);
          return reconnect.isVisible();
        },
        { intervals: [100] },
      )
      .toBe(true);
    expect(grants).toBeGreaterThan(1);
    grants = 0;
  };
}
