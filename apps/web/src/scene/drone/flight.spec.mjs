import { test, expect } from "@playwright/test";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { createInterface } from "node:readline";

// Local API with its own empty test database and DRONE_SCANS=owner.
const out = process.env.DRONE_SHOTS;
const port = Number(process.env.DRONE_API_PORT);
async function routeLocal(p) {
  await p.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    url.port = String(port);
    await route.continue({ url: url.href });
  });
  await p.route(/^https?:\/\/(?!127\.0\.0\.1[:/])/, (route) => route.abort());
}
async function flight(page, args, check) {
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await routeLocal(page);
  const phoneId = randomUUID();
  if (args.includes("--question")) args.push("--question-id", phoneId);
  const sender = spawn(
    "uv",
    ["run", "python", "-m", "sim.drone", "--port", String(port), ...args],
    { cwd: "../../tools/live", stdio: ["ignore", "pipe", "inherit"] },
  );
  const done = once(sender, "exit");
  try {
    const line = createInterface({ input: sender.stdout });
    const [title] = await Promise.race([once(line, "line"), done]);
    expect(title).toMatch(/^Simulated scene.html#/);
    await page.goto("/" + title.split(" ")[1]);
    await check(phoneId);
    // Release software rendering once the assertions and captures are complete.
    if (!page.isClosed()) await page.close();
    expect(errors).toEqual([]);
    expect((await done)[0]).toBe(0);
  } finally {
    if (sender.exitCode === null) sender.kill();
  }
}

// Only the simulated sender and this native client know the phone's UUID.
async function decide(page, request, questionId) {
  const url = new URL(request.url());
  url.port = String(port);
  const outcome = await page.request.post(url.href, {
    data: { ...request.postDataJSON(), questionId, choice: "notNow" },
  });
  expect(outcome.ok()).toBe(true);
  expect((await outcome.json()).phoneDecided).toBe(true);
}

test("Simulated drone paints the room, goes quiet and recovers", async ({ page }) => {
  await flight(page, ["--frames", "28", "--pause-at", "22"], async () => {
    const panel = page.locator("article[data-signal]");
    await expect(panel.getByRole("status")).toHaveText("Flying");
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            document
              .getAnimations()
              .filter((a) => a.effect?.getComputedTiming().iterations === Infinity).length,
        ),
      )
      .toBe(0);
    await expect(panel.locator("h3 small")).toHaveText("Simulated");
    const stage = page.locator(".stage");
    await expect
      .poll(async () => Number(await stage.getAttribute("data-keyframes")))
      .toBeGreaterThanOrEqual(6);

    await paints(page);
    await expect(panel.locator(".preview img")).toBeVisible();
    await panel.getByRole("button", { name: "Enlarge Neo 2" }).click();
    await expect(page.getByRole("dialog", { name: "Camera", exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog", { name: "Camera", exact: true })).toBeHidden();
    if (out) await page.screenshot({ path: out + "/flight.png" });
    await expect(panel.getByRole("status")).toHaveText("Flying");
    await paints(page);
    // A busy software renderer can fall behind before the deliberate
    // interruption. Assert the actual pause point before timing its loss.
    await expect(stage).toHaveAttribute("data-keyframes", "22", { timeout: 25000 });
    await expect(panel.getByRole("status")).toHaveText("Stale", { timeout: 25000 });
    if (out) await page.screenshot({ path: out + "/stale.png" });
    await expect
      .poll(() => panel.getByRole("status").textContent(), { intervals: [100] })
      .toBe("Lost");
    await expect(panel.getByRole("status")).toHaveText("Flying");
    await expect
      .poll(async () => Number(await stage.getAttribute("data-keyframes")))
      .toBeGreaterThan(22);
  });
});

// A populated store does not prove the GPU actually painted the stage.
// Sample the rendered page, away from the header, sidebar and floating controls.
async function paints(page) {
  const stage = page.locator(".stage canvas");
  await expect
    .poll(async () => Number(await stage.getAttribute("data-real-textured")))
    .toBeGreaterThan(0);
  // Each measured grid fits its own JPEG. Subdividing each into dozens of
  // projectors starves distant surfaces while the nearest ones keep changing.
  await expect
    .poll(() =>
      stage.evaluate(
        (canvas) =>
          Number(canvas.dataset.realCells) <= Number(canvas.parentElement.dataset.keyframes),
      ),
    )
    .toBe(true);
  await expect
    .poll(async () => {
      const box = await stage.boundingBox();
      if (!box) return false;
      // Crop after capture. Chromium briefly crops the whole video stream
      // when the compositor itself is asked for a clipped screenshot.
      const bytes = await page.screenshot();
      return page.evaluate(
        async ({ b64, box }) => {
          const img = new Image();
          img.src = "data:image/png;base64," + b64;
          await img.decode();
          const target = document.createElement("canvas");
          target.width = img.width;
          target.height = img.height;
          const ctx = target.getContext("2d");
          ctx.drawImage(img, 0, 0);
          const scale = img.width / window.innerWidth;
          const pixels = ctx.getImageData(
            box.x * scale,
            (box.y + box.height * 0.2) * scale,
            box.width * scale,
            box.height * 0.65 * scale,
          ).data;
          let marker = false,
            warm = 0;
          for (let i = 0; i < pixels.length; i += 4) {
            const [r, g, b] = [pixels[i], pixels[i + 1], pixels[i + 2]];
            if (g > 175 && b > 170 && r < 100) marker = true;
            if (r > 150 && r > g && g > b) warm++;
            // Require an area of furniture, not just a first coloured triangle.
            if (marker && warm > pixels.length / 4 / 100) return true;
          }
          return false;
        },
        { b64: bytes.toString("base64"), box },
      );
    })
    .toBe(true);
}
const card = (tab) => tab.locator(".mission-question");
const button = (tab, choice) => card(tab).getByRole("button", { name: choice });

for (const phone of [false, true]) {
  test.describe(phone ? "phone" : "desktop", () => {
    test.use(phone ? { viewport: { width: 390, height: 844 }, isMobile: true } : {});
    if (phone)
      test("framing before a mission", async ({ page }) => {
        await flight(page, ["--frames", "19"], async () => {
          await page.getByRole("button", { name: "Cameras, 1" }).click();
          await expect(page.locator("article[data-signal] small")).toBeVisible();
          await expect(page.locator("article[data-signal] .preview img")).toBeVisible();
          await expect
            .poll(async () => Number(await page.locator(".stage").getAttribute("data-keyframes")))
            .toBeGreaterThanOrEqual(6);
          await paints(page);
          await expect(page.locator("article[data-signal]").getByRole("status")).toHaveText(
            "Flying",
          );
          if (out) await page.screenshot({ path: out + "/mobile.png" });
        });
      });
    for (const [site, choice] of [
      ["studio", "Scan it too"],
      ["factory", "Not now"],
      ["property", "Don't ask"],
    ]) {
      test(`${site} · ${choice}`, async ({ page }) => {
        await flight(page, ["--frames", "28", "--site", site, "--question"], async (phoneId) => {
          const pick = button(page, choice);
          await expect(pick).toBeEnabled();
          const size = () =>
            page
              .locator('[data-area="mayFly"]')
              .evaluate((area) => area.getBoundingClientRect().width);
          const asked = await size();
          await expect(page.locator(".centre")).toHaveCount(0);
          await expect(card(page).locator("small")).toHaveText("Simulated");
          await expect(card(page).locator("img")).toBeVisible();
          await expect(page.locator("[data-lit]")).toBeVisible();
          await expect(page.locator("[data-area]")).toHaveCount(5);
          await expect(page.locator("[data-badge=found]:visible")).toHaveCount(1);
          await expect(page.locator(".mission-areas")).not.toContainText("±");
          await expect(card(page)).not.toContainText("±");
          if (site === "studio") {
            const appearance = (name) =>
              button(page, name).evaluate((el) => {
                const s = getComputedStyle(el);
                return [
                  s.width,
                  s.height,
                  s.borderRadius,
                  s.border,
                  s.background,
                  s.color,
                  s.font,
                  s.opacity,
                ];
              });
            expect(await appearance("Not now")).toEqual(await appearance("Scan it too"));
            await button(page, "Outline").click();
            await expect(card(page)).toContainText("±");
            await button(page, "Outline").click();
          }
          await expect
            .poll(async () => Number(await page.locator(".stage").getAttribute("data-keyframes")))
            .toBeGreaterThanOrEqual(8);
          // The card lies on top of the room, but never on the area it asks about.
          const [left, right, bottom] = await page.locator(".stage").evaluate((stage) => {
            const box = stage.getBoundingClientRect();
            const top = stage.querySelector(".mission-question").getBoundingClientRect().top;
            const area = stage.querySelector("[data-lit]").getBoundingClientRect();
            return [area.left - box.left, box.right - area.right, top - area.bottom];
          });
          expect(left).toBeGreaterThanOrEqual(0);
          expect(right).toBeGreaterThanOrEqual(0);
          expect(bottom).toBeGreaterThan(0);
          const tile = page.locator("article[data-signal]");
          await expect(tile.locator(".preview img")).toHaveCount(1);
          await expect(tile.getByRole("status", { includeHidden: true })).toHaveText("Flying");
          if (!phone) await expect(tile).toBeVisible();
          await expect(pick).toBeEnabled();
          if (out)
            await page.screenshot({ path: out + "/" + site + (phone ? "-phone" : "") + ".png" });
          if (site === "studio" && phone) {
            await page.context().setOffline(true);
            await expect(card(page).getByRole("status")).toHaveText("Offline");
            await expect(pick).toBeDisabled();
            await page.context().setOffline(false);
            await expect(pick).toBeEnabled();
          }
          // The whole button takes the tap, not only the part clear of the timeline.
          expect(
            await pick.evaluate((el) => {
              const { left, top, width, height } = el.getBoundingClientRect();
              return [0.1, 0.5, 0.9].every((y) =>
                el.contains(document.elementFromPoint(left + width / 2, top + height * y)),
              );
            }),
          ).toBe(true);
          // The room goes on growing underneath, and the view stays as large as it was.
          expect(Math.abs((await size()) / asked - 1)).toBeLessThan(0.03);
          const tap = page.waitForRequest("**/answer");
          await pick.click();
          await expect(page.locator(".mission-receipt")).toHaveText("Sent · " + choice);
          const suffix = phone ? "-phone.png" : ".png";
          if (out && site === "studio") await page.screenshot({ path: out + "/sent" + suffix });
          await decide(page, await tap, phoneId);
          await expect(page.locator(".mission-receipt")).toHaveText("Phone decided · Not now");
          if (out && site === "studio")
            await page.screenshot({ path: out + "/phone-decided" + suffix });
          await expect(card(page)).toHaveCount(0);
          await expect(page.locator("[data-area=found]")).toHaveCount(1);
          const follow = page.getByRole("button", { name: "Follow" });
          await follow.click();
          await expect(follow).toHaveAttribute("aria-pressed", "true");
          await page.waitForTimeout(1500);
          if (out) await page.screenshot({ path: out + "/follow-" + site + suffix });
          await page.getByRole("button", { name: "Room" }).click();
          await expect(follow).toHaveAttribute("aria-pressed", "false");
        });
      });
    }
  });
}

test.describe("two owners", () => {
  for (const [site, choice] of [
    ["studio", "Scan it too"],
    ["factory", "Not now"],
    ["property", "Don't ask"],
  ]) {
    test(`${site} · both screens follow the phone decision`, async ({ page, browser }) => {
      await flight(page, ["--frames", "27", "--site", site, "--question"], async (phoneId) => {
        const phone = await browser.newPage({
          viewport: { width: 390, height: 844 },
          isMobile: true,
        });
        try {
          await routeLocal(phone);
          await phone.goto(page.url());
          for (const tab of [page, phone]) await expect(button(tab, choice)).toBeEnabled();
          await expect
            .poll(async () => Number(await page.locator(".stage").getAttribute("data-keyframes")))
            .toBeGreaterThanOrEqual(10);
          const [first, second] = site === "factory" ? [phone, page] : [page, phone];
          const tap = first.waitForRequest("**/answer");
          await button(first, choice).click();
          await expect(first.locator(".mission-receipt")).toHaveText("Sent · " + choice);
          await expect(second.locator(".mission-receipt")).toHaveText("Sent · " + choice);
          await decide(first, await tap, phoneId);
          for (const tab of [page, phone]) {
            await expect(tab.locator(".mission-receipt")).toHaveText("Phone decided · Not now");
            await expect(card(tab)).toHaveCount(0);
            await expect(tab.locator("[data-area=found]")).toHaveCount(1);
          }
          if (out && site === "studio") {
            const video = page.video();
            await expect(page.locator(".mission-receipt")).toBeHidden();
            await page.close();
            if (video) await video.saveAs(out + "/mission.webm");
          }
        } finally {
          await phone.close();
        }
      });
    });
  }
});
