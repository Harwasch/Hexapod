/** The /report page: opened from a place's Report link, checked, sent, and confirmed. */
import { expect, test } from "@playwright/test";

test("a report is checked, sent with its place, and confirmed", async ({ page }) => {
  const bodies: unknown[] = [];
  let status = 429;
  await page.route("**/api/v1/reports", (route) => {
    bodies.push(route.request().postDataJSON());
    return route.fulfill({ status, json: { status: "received" } });
  });
  await page.goto("/report?place=6b167207-8b3f-4a16-a707-60f30a1715d0");
  await expect(page.getByLabel("Place")).toHaveValue("6b167207-8b3f-4a16-a707-60f30a1715d0");

  const send = page.getByRole("button", { name: "Send" });
  await send.click();
  await expect(page.getByRole("alert")).toHaveText("Enter a reason.");
  await expect(page.getByLabel("Reason")).toBeFocused();
  expect(bodies).toHaveLength(0);

  // A refused send keeps what was typed, so it can be sent again.
  await page.getByLabel("Reason").fill("My house is in it");
  await send.click();
  await expect(page.getByRole("alert")).toContainText("Try again in a minute");
  await expect(page.getByLabel("Reason")).toHaveValue("My house is in it");

  status = 202;
  await send.click();
  await expect(page.getByRole("status")).toHaveText("Report sent");
  await expect(send).toBeHidden();
  expect(bodies.at(-1)).toEqual({
    place: "6b167207-8b3f-4a16-a707-60f30a1715d0",
    reason: "My house is in it",
    email: null,
    website: "",
  });
});
