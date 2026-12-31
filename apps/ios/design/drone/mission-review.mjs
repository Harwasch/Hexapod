import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "../../../web/node_modules/@playwright/test/index.mjs";
const out = process.argv[2],
  fast = process.argv.includes("--draft");
const browser = await chromium.launch({ args: ["--disable-gpu", "--renderer-process-limit=2"] });
const errors = [];
const questionsOnly = process.argv.includes("--questions");
try {
  for (const [width, height] of [
    [393, 852],
    [320, 568],
    [440, 956],
  ]) {
    for (const place of ["property", "factory", "room"]) {
      const dir = out + "/" + width + "/" + place;
      await mkdir(dir, { recursive: true });
      const p = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 2 });
      p.on("pageerror", (e) => errors.push(e.message));
      for (const large of [false, true]) {
        if (
          fast &&
          ((width === 440 && place !== "factory") ||
            (width === 320 && !large) ||
            (width !== 320 && large))
        )
          continue;
        const url = new URL(
          "index.html?still&" + place + (large ? "&large&reduce" : ""),
          import.meta.url,
        );
        await p.goto(url.href);
        await p.evaluate(() => document.fonts.ready);
        const states = questionsOnly
          ? ["question", "offline", "accepted", "voice-answer", "declined", "silent", "unanswered"]
          : fast
            ? ["mission", "outline", "volume", "question", "unanswered", "remaining"]
            : await p.evaluate(
                "Object.keys(guide.stages).concat(['typed','second','complete','question','offline','unanswered','accepted','declined','silent','searching','confirm','joining','missing','ready','launch','turn','lock','explore','lost','low','home','blocked','reconnect','unknown','land','stop','copy','wifi','retry','done'])",
              );
        if (!questionsOnly && place === "property") states.push(fast ? "wires" : "grounds");
        for (const id of states) {
          if (id === "wires" && place !== "property") continue;
          if (id === "voice-answer") {
            await p.evaluate('inspectStage("question"); guide.spoken("yes")');
            assert.equal(await p.evaluate("guide.answer"), "yes");
          } else await p.evaluate((id) => globalThis.inspectStage(id), id);
          if (errors.length) throw Error(errors.join("\n"));
          if (id === "question" || id === "offline") {
            assert.equal(
              await p.locator("article").evaluate((el) => getComputedStyle(el).opacity),
              "1",
            );
          }
          await p.screenshot({
            animations: "disabled",
            path: dir + "/" + (large ? "large-" : "") + id + ".png",
          });
        }
      }
      await p.close();
    }
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
