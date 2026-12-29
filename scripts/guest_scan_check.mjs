/** A visitor's whole path on the live website, as a phone and as a computer: does it work, how
 * fast. Run by phone-smoke.yml (check = guest) with Playwright installed beside it.
 *
 *     node scripts/guest_scan_check.mjs <website> <video.mjpeg> <folder for pictures> <home page>
 *
 * The phone starts at the home page's own scan button.
 *
 * Uses one of the day's visitor scans. Nothing is saved: the server erases it within a day.
 * The log is public, so it never prints an address, id or key.
 */
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { chromium, devices } from "playwright";

const [site, video, out, home] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
let failed = false;
const say = (ok, text) => {
  failed ||= !ok;
  console.info((ok ? "PASS " : "FAIL ") + text);
};
const took = (since) => ((Date.now() - since) / 1000).toFixed(1) + " s";
const browser = await chromium.launch({
  args: [
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    "--use-file-for-fake-video-capture=" + video,
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
  ],
});
/** Share of the middle of the screen that shows something other than the dark, empty room. The
 * page's own word that a photo arrived says nothing about whether it was drawn. */
async function drawn(page) {
  const { width, height } = page.viewportSize();
  const clip = { x: 0, y: height * 0.2, width, height: height * 0.62 };
  const png = (await page.screenshot({ clip })).toString("base64");
  return page.evaluate(async (data) => {
    const image = new Image();
    image.src = "data:image/png;base64," + data;
    await image.decode();
    const canvas = new OffscreenCanvas(image.width, image.height);
    const context = canvas.getContext("2d");
    context.drawImage(image, 0, 0);
    const { data: px } = context.getImageData(0, 0, canvas.width, canvas.height);
    let lit = 0;
    for (let i = 0; i < px.length; i += 4) lit += Math.max(px[i], px[i + 1], px[i + 2]) > 90;
    return lit / (px.length / 4);
  }, png);
}
const errors = [];
const watch = (page) => {
  page.on("pageerror", (error) => errors.push(error.name));
  page.on("response", (reply) => {
    if (reply.status() >= 500) errors.push("HTTP " + String(reply.status()));
  });
};
try {
  const desk = await (await browser.newContext()).newPage();
  watch(desk);
  let since = Date.now();
  await desk.goto(site + "/scan");
  await desk.getByTestId("phone-qr").waitFor({ timeout: 30_000 });
  say(
    new URL(desk.url()).pathname.startsWith("/scene"),
    "computer: code showing after " + took(since),
  );
  await desk.screenshot({ path: join(out, "computer.png") });
  await desk.close();

  const { defaultBrowserType: _, ...pixel } = devices["Pixel 7"];
  const phone = await (await browser.newContext({ ...pixel, permissions: ["camera"] })).newPage();
  watch(phone);
  await phone.goto(home);
  await phone.locator("[data-scan]:visible").first().click();
  await phone.locator("#by-phone").click();
  since = Date.now();
  await phone.waitForURL(site + "/scan*", { timeout: 30_000 });
  say(true, "phone: home page button opens the scanner after " + took(since));
  since = Date.now();
  await phone.waitForFunction(
    () => document.querySelector(".cap-record")?.disabled === false,
    null,
    { timeout: 30_000 },
  );
  say(!phone.url().includes("wo_pk_"), "phone: ready to scan after " + took(since));
  const button = phone.locator(".cap-record");
  await button.click();
  await phone.waitForTimeout(45_000);
  await phone.screenshot({ path: join(out, "scanning.png") });
  await button.click();
  since = Date.now();
  await phone.getByRole("button", { name: "Save and get the detailed scan" }).waitFor();
  const shown = phone.locator(".guest .stage[data-shown]").waitFor({ timeout: 60_000 });
  const stored = phone
    .getByRole("progressbar")
    .waitFor({ state: "detached", timeout: 120_000 })
    .then(
      async () => (await phone.getByRole("button", { name: "Try upload again" }).count()) === 0,
    );
  say(
    await shown.then(
      () => true,
      () => false,
    ),
    "phone: first photo of the quick 3D arrived after " + took(since),
  );
  await phone.screenshot({ path: join(out, "arrived.png") });
  let share = await drawn(phone);
  while (share < 0.05 && Date.now() - since < 90_000) {
    await phone.waitForTimeout(2000);
    share = await drawn(phone);
  }
  say(
    share >= 0.05,
    `phone: quick 3D on screen after ${took(since)}, ${String(Math.round(share * 100))}% of the view`,
  );
  await phone.waitForTimeout(4000);
  await phone.screenshot({ path: join(out, "quick-3d.png") });
  say(await stored.catch(() => false), "phone: recording stored");
  await phone.getByRole("button", { name: "Save and get the detailed scan" }).click();
  await phone.getByRole("heading", { name: "Save your scan" }).waitFor();
  const ways = await phone.getByRole("button", { name: /Google|Email me a code/ }).count();
  say(ways === 2, "phone: asked to sign up to save");
  await phone.screenshot({ path: join(out, "save.png") });
} catch (error) {
  // The first line only: the rest of a Playwright message can quote the page's address.
  say(
    false,
    String(error.message)
      .split("\n")[0]
      .replace(/https?:\S+/g, "<address>"),
  );
}
say(errors.length === 0, "no errors: " + (errors.join(", ") || "none"));
await browser.close();
process.exit(failed ? 1 : 0);
