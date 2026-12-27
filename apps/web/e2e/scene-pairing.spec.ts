import { expect, test } from "@playwright/test";
import { execFileSync, spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { tmpdir } from "node:os";

const live = resolve(import.meta.dirname, "../../../tools/live");
// PAIR_SHOTS=<folder> writes the pairing and place screenshots there at 2x.
const shots = process.env.PAIR_SHOTS;
test.use({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: shots ? 2 : 1,
  trace: "off",
});

test("Device shows a code, the phone redeems it and streams into that place", async ({
  page,
  request,
}) => {
  const state = resolve(tmpdir(), "pairing-" + randomUUID());
  const env = { ...process.env, LIVE_STATE: state, API_WRITE_TOKEN: "" };
  const { api } = JSON.parse(
    execFileSync(resolve(live, "scripts/dev-up.sh"), ["--synthetic", "--no-workers"], {
      env,
      encoding: "utf8",
    }),
  ) as { api: string };
  let publisher: ReturnType<typeof spawn> | undefined;
  let place: string | undefined;
  const shot = async (name: string) => {
    if (!shots) return;
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: resolve(shots, name + ".png") });
  };
  try {
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html");
    await page.getByRole("button", { name: "New place" }).first().click();
    const dialog = page.getByRole("dialog", { name: "New place" });
    await dialog.getByLabel("Name").fill("Kitchen");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(page.getByRole("heading", { name: "Kitchen" })).toBeVisible();
    place = decodeURIComponent(new URL(page.url()).hash.slice(1));
    await expect(page.getByTestId("pair-code")).toHaveCount(0);
    await page.getByRole("button", { name: "Add device" }).click();
    await page.getByRole("button", { name: "Phone" }).click();
    const code = page.getByTestId("pair-code");
    await expect(code).toHaveText(/^[0-9A-Z]{4}-[0-9A-Z]{4}$/);
    const qr = page.getByTestId("pair-qr");
    await expect(qr).toBeVisible();
    await qr.evaluate((image) => (image as HTMLImageElement).decode());
    await expect(page.getByTestId("pair-left")).toHaveText(/^\d+:\d\d$/);
    await shot("pairing");

    // The phone: redeem the code, then admit a scan naming the place.
    const instance = { "X-Hex-Phone-Instance": randomUUID() };
    const redeemed = await request.post(api + "/places/pairing/redeem", {
      data: { code: await code.textContent() },
      headers: instance,
    });
    expect(redeemed.status()).toBe(200);
    expect(await redeemed.json()).toEqual({ placeId: place, name: "Kitchen" });
    const again = await request.post(api + "/places/pairing/redeem", {
      data: { code: await code.textContent() },
      headers: instance,
    });
    expect(again.status()).toBe(404);
    await page.getByRole("button", { name: "Close" }).click();
    const [baseline] = JSON.parse(
      execFileSync(
        ".venv/bin/python",
        [
          "-c",
          `
import json
from sim.places import baseline, walk, evidence
print(json.dumps([evidence(walk(baseline(),None,83)[0])]))
`,
        ],
        { cwd: live, encoding: "utf8", maxBuffer: 4 * 1024 * 1024 },
      ),
    ) as [unknown[]];
    const admitted = await request.post(api + "/places/phone", {
      data: {
        scanId: randomUUID(),
        name: "Kitchen",
        placeId: place,
        simulated: true,
        keyframes: baseline,
      },
      headers: instance,
    });
    expect(admitted.status()).toBe(201);
    const grant = (await admitted.json()) as { sceneId: string; identity: string; result: string };
    expect(grant.sceneId).toBe(place);
    // The first visit to the new place sets its frame.
    expect(grant.result).toBe("new");
    publisher = spawn(
      ".venv/bin/python",
      ["-m", "sim", api + "/scenes/" + place, "--sensor", grant.identity.slice(7)],
      { cwd: live, env, stdio: "ignore" },
    );
    await page.reload();
    await expect(page.locator("article[data-level] .preview video")).toHaveCount(1);
    await expect(page.locator(".stage")).toHaveAttribute("data-keyframes", /^[1-9]/);
    await expect(page.locator(".scene-status")).toHaveCount(0);
    await expect(page.getByText("Simulated").first()).toBeVisible();
    await expect
      .poll(() =>
        page
          .locator("article[data-level] .preview video")
          .evaluate((video) => (video as HTMLVideoElement).readyState),
      )
      .toBeGreaterThanOrEqual(2);
    await shot("place");
  } finally {
    await page.close();
    publisher?.kill();
    if (place) await request.delete(api + "/scenes/" + place);
    execFileSync(resolve(live, "scripts/dev-down.sh"), { env });
  }
});
