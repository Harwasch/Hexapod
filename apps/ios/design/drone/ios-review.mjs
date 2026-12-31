import { rehearsal } from "./rehearsal.mjs";
import assert from "node:assert/strict";
import { mkdir, readFile } from "node:fs/promises";
import { firefox } from "../../../web/node_modules/@playwright/test/index.mjs";

const out = process.argv[2];
const board = await readFile(new URL("../redesign/Scene.dc.html", import.meta.url), "utf8");
const scene = board.match(/<svg[\s\S]*?<\/svg>/)[0].replace(/<sc-if[\s\S]*?<\/sc-if>/g, "");
const browser = await firefox.launch();
const errors = [];
try {
  for (const [width, height] of [
    [320, 568],
    [393, 852],
    [440, 956],
  ]) {
    const dir = out + "/" + width;
    await mkdir(dir, { recursive: true });
    const p = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 2 });
    const visit = await rehearsal(p);
    p.on("pageerror", (e) => errors.push(e.message));
    for (const large of [false, true]) {
      const params = large ? "&large&reduce" : "";
      const shot = async (name) => {
        await p.evaluate(() => document.fonts.ready);
        const path = dir + "/" + (large ? "large-" : "") + name + ".png";
        await p.screenshot({ animations: "disabled", path });

        const problems = await p.evaluate(() => {
          const issues = [];
          for (const face of document.fonts)
            if (face.status !== "loaded") issues.push(face.family + " " + face.status);
          for (const el of document.querySelectorAll("footer, header, button, h1")) {
            if (!el.clientWidth || getComputedStyle(el).visibility === "hidden") continue;
            const r = el.getBoundingClientRect();
            if (
              r.x < 0 ||
              r.y < 0 ||
              r.right > innerWidth ||
              r.bottom > innerHeight ||
              el.scrollWidth > el.clientWidth + 1
            )
              issues.push(el.outerHTML.slice(0, 60));
            if (
              el.closest("main[data-state]") &&
              el.matches("button") &&
              (getComputedStyle(el).backgroundColor === "rgb(245, 244, 240)") !==
                el.matches(".stop")
            )
              issues.push(el.textContent);
          }
          return issues;
        });
        if (problems.length) errors.push({ path, problems });
      };
      for (const on of [false, true]) {
        await visit("camera.html?still" + params + (on ? "&drone" : ""));
        await p.evaluate((svg) => {
          document.querySelector("main").insertAdjacentHTML("afterbegin", svg);
          document
            .querySelector("main > svg")
            .setAttribute("preserveAspectRatio", "xMidYMid slice");
        }, scene);
        assert.equal(await p.locator("#drone").count(), Number(on));
        await shot(on ? "camera-on" : "camera-off");
        if (on) {
          const drone = await p.locator("#drone").boundingBox();
          assert.ok(drone.x + drone.width < (width - 88) / 2);
        }
      }
      await visit("index.html?still&property" + params);
      await p.evaluate(() => document.fonts.ready);
      for (const name of [
        "mission",
        "outline",
        "volume",
        "confirmed",
        "confirm",
        "ready",
        "explore",
        "question",
        "landed",
        "done",
      ]) {
        await p.evaluate((id) => globalThis.inspectStage(id), name);
        await shot(name);
        if (name === "question") {
          const gap = await p.evaluate(
            () =>
              document.querySelector(".stop").getBoundingClientRect().top -
              Math.max(
                ...[...document.querySelectorAll("article button")].map(
                  (el) => el.getBoundingClientRect().bottom,
                ),
              ),
          );
          console.info(width, large ? "large" : "normal", "Stop gap", gap);
          assert.ok(gap >= 75);
        }
      }
    }
    await p.close();
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
