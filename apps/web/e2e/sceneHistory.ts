import type { Page } from "@playwright/test";

/** Open the place's History, where its scans and events are listed. */
export const openHistory = (page: Page) => page.getByRole("button", { name: "History" }).click();
