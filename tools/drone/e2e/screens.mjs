// Rehearsal controls over the recorded map and video. Freeze the design clock.
import { chromium } from "../../../apps/web/node_modules/@playwright/test/index.mjs";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { resolve, join } from "node:path";
const root = resolve(process.argv[2]);
const read = async (name) => JSON.parse(await readFile(join(root, name), "utf8"));
const place = await read("place.json");
const metrics = await read("metrics.json");
const dir = join(root, "phone");
await mkdir(dir, { recursive: true });
const browser = await chromium.launch({ args: ["--disable-gpu", "--disable-dev-shm-usage"] });
try {
  const page = await browser.newPage({
    viewport: { width: 393, height: 852 },
    deviceScaleFactor: 1.25,
  });
  page.on("pageerror", (err) => {
    throw err;
  });
  const link = new URL(
    "../../../apps/ios/design/drone/index.html?still&" +
      (place.site === "home" ? "room" : "property"),
    import.meta.url,
  );
  await page.goto(link.href);
  await page.evaluate(() => document.fonts.ready);
  const capture = async (name, stage, frame = null) => {
    const slots = await page.evaluate(
      ({ stage, frame, sentence, limit }) => {
        window.inspectStage(stage);
        const field = document.querySelector("#instruction");
        if (field) field.value = sentence;
        if (stage === "typed") field.dispatchEvent(new Event("input"));
        if (frame) {
          const stats = document.querySelector(".stats");
          const pct = Math.round(frame.coverage * 100);
          if (stats) {
            stats.replaceChildren();
            for (const val of [
              (frame.telemetry.height ?? 0).toFixed(1) + " m",
              pct + "%",
              frame.telemetry.batteryPercent + "%",
            ]) {
              const span = document.createElement("span");
              span.textContent = val;
              stats.append(span);
            }
            document.querySelector("progress").value = frame.coverage;
          }
          if (stage === "question") {
            const cost = document.querySelector(".cost");
            cost.firstChild.textContent = frame.question.target.area.name;
            cost.lastChild.textContent = Math.ceil(frame.question.target.batteryPercent) + "%";
          }
        }
        if (stage === "confirmed") {
          const numbers = document.querySelectorAll(".numbers span");
          numbers[0].textContent = "1 area";
          numbers[1].textContent = Number(limit.toFixed(2)) + " m max";
          numbers[2].textContent = "2 batteries";
        }
        if (!frame) document.querySelector(".stats")?.remove();
        const slots = ["aside", ".visuals canvas:first-child", ".visuals canvas:last-child"].map(
          (selector) => {
            const el = document.querySelector(selector);
            if (!el || !el.offsetWidth) return null;
            const { x, y, width, height } = el.getBoundingClientRect();
            return [x, y, width, height].map((n) => Math.round(n * devicePixelRatio));
          },
        );
        const hidden = ["#world", "#feed", "#overlay", "#craft", "#edges", ".visuals canvas"];
        for (const el of document.querySelectorAll(hidden.join(","))) el.style.opacity = "0";
        return slots;
      },
      { stage, frame, sentence: place.request.instruction, limit: place.proposal.heightLimit },
    );
    await writeFile(join(dir, name + ".json"), JSON.stringify(slots));
    await page.addStyleTag({
      content:
        "html,body,main{background:transparent!important} aside{background:transparent!important}",
    });
    await page.screenshot({
      path: join(dir, name + ".png"),
      omitBackground: true,
      animations: "disabled",
    });
  };
  for (const stage of ["typed", "scanning", "confirmed", "confirm", "battery", "copy", "done"])
    await capture(stage, stage);
  for (let leg = 0; leg < metrics.length; leg++) {
    const files = (await readdir(join(root, String(leg))))
      .filter((n) => /^\d+.json$/.test(n))
      .sort();
    const samples = await Promise.all(files.map((name) => read(leg + "/" + name)));
    const stages = new Set([
      "turn",
      "lock",
      "launch",
      "ready",
      "explore",
      "land",
      "lost",
      "stop",
      "low",
      "home",
    ]);
    let last = "",
      then = -Infinity;
    const shots = [];
    for (const frame of samples) {
      const stage = frame.screen === "obstructed" ? "blocked" : frame.screen;
      if (stage !== "blocked" && !stages.has(stage)) continue;
      if (stage === last && frame.time - then < 1) continue;
      const key = leg + "-" + shots.length + "-" + stage;
      await capture(key, stage, frame);
      shots.push({ key, time: frame.time });
      last = stage;
      then = frame.time;
    }
    await writeFile(join(dir, leg + "-screens.json"), JSON.stringify(shots));
    const question = samples.find((f) => f.question);
    if (question) await capture(leg + "-question", "question", question);
  }
} finally {
  await browser.close();
}
