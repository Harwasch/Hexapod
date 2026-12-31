import { rehearsal } from "./rehearsal.mjs";
import assert from "node:assert/strict";
import { firefox } from "../../../web/node_modules/@playwright/test/index.mjs";

const browser = await firefox.launch();
const errors = [];
async function checkPrototype() {
  const p = await browser.newPage({ viewport: { width: 393, height: 852 }, deviceScaleFactor: 2 });
  const visit = await rehearsal(p);
  p.on("pageerror", (e) => errors.push(e.message));
  p.setDefaultTimeout(4500);
  async function load(params) {
    await visit("index.html?" + params);
    await p.evaluate(() => document.fonts.ready);
  }
  const stage = () => p.getAttribute("main", "data-state");
  const go = (id) => p.evaluate((id) => globalThis.inspectStage(id), id);
  const button = (name) => p.getByRole("button", { name, exact: true });
  const click = (name) => button(name).click();
  const field = p.getByRole("textbox", { name: "Scan request" });
  const press = async (text) => {
    await field.fill(text);
    await field.press("Enter");
  };
  const plan = async () => JSON.parse(await p.evaluate("guide.snapshot()"));
  const finish = () => p.evaluate("next()");
  const answer = () => p.evaluate("guide.answer");
  const questionsOnly = process.argv.includes("--questions");
  for (const site of ["room", "property", "factory"]) {
    for (const large of [false, true]) {
      await load(site + "&still" + (large ? "&large&reduce" : ""));
      for (const [width, height] of [
        [320, 568],
        [393, 852],
        [440, 956],
      ]) {
        const context = site + " " + width + (large ? " large" : "");
        await p.setViewportSize({ width, height });
        await go("question");
        const answers = p.locator(".question .pair-actions button");
        assert.deepEqual(await answers.allTextContents(), ["Not now", "Scan it too"]);
        const styles = await answers.evaluateAll((nodes) =>
          nodes.map((node) => {
            const css = getComputedStyle(node);
            const rect = node.getBoundingClientRect();
            const label = document.createRange();
            label.selectNodeContents(node);
            return {
              fill: css.backgroundColor,
              ink: css.color,
              border: css.boxShadow,
              weight: css.fontWeight,
              size: css.fontSize,
              height: rect.height,
              width: rect.width,
              lines: label.getClientRects().length,
              fits: node.scrollWidth <= node.clientWidth,
            };
          }),
        );
        const [left, right] = styles;
        assert.deepEqual(left, right, context + " answers must have equal weight");
        assert.equal(left.fill, "rgb(45, 48, 48)", context);
        assert.match(left.border, /rgba\(245, 244, 240,/, context);
        assert.equal(left.ink, "rgb(245, 244, 240)", context);
        assert.equal(left.lines, 1, context);
        assert.ok(left.fits && left.height >= 44, context);
        const stop = await button("Stop").boundingBox();
        assert.equal(
          await button("Stop").evaluate((el) => getComputedStyle(el).backgroundColor),
          left.ink,
          context,
        );
        const bottom = await p
          .locator("article button")
          .evaluateAll((nodes) => Math.max(...nodes.map((n) => n.getBoundingClientRect().bottom)));
        const stats = await p.locator(".stats").boundingBox();
        const gap = stop.y - bottom;
        assert.ok(gap >= 75 && stop.y + stop.height <= height, context + " Stop gap " + gap);
        assert.ok(
          stats.y - bottom >= (height < 730 ? 28 : height < 900 ? 40 : 52),
          context + " space above telemetry",
        );
        const q = await p.locator("article").boundingBox();
        const drone = await p.locator("#overlay .airframe").boundingBox();
        const clearance = q.y - drone.y - drone.height;
        assert.ok(clearance > 0, context + " drone clearance " + clearance);
        console.info(context, "Stop gap", gap, "drone clearance", clearance.toFixed(1));
        assert.equal(await p.getByRole("img", { name: "Listening for yes or no" }).count(), 1);
        assert.equal(await p.getByRole("img", { name: /highlighted/ }).count(), 1);
        assert.equal(await p.evaluate("document.getAnimations().length"), 0);
        assert.ok(await p.getByText("Simulated").isVisible());
        await p.evaluate('guide.spoken("yes")');
        assert.equal(await answer(), "yes");
        assert.equal(await stage(), "explore");
        const receipt = await p.locator(".receipt").boundingBox();
        assert.ok(receipt.y > drone.y + drone.height, context + " answer covers drone");
        assert.deepEqual(await button("Stop").boundingBox(), stop, context + " Stop moved");
        assert.equal(await p.locator("article").count(), 0);
        await go("question");
        await click("Scan it too");
        assert.equal(await answer(), "yes");
        assert.equal(await stage(), "explore");
        assert.deepEqual(
          await button("Stop").boundingBox(),
          stop,
          context + " Stop moved after tap",
        );
        await go("unanswered");
        assert.equal(await p.locator(".add").count(), 1);
        assert.equal(await button("Stop").count(), 0);
        if (!questionsOnly && large) {
          await go("outline");
          assert.equal(await p.locator("#edges button").count(), 4);
          assert.ok(
            await p.evaluate(
              'document.querySelector("footer").scrollWidth<=document.querySelector("footer").clientWidth+1',
            ),
            site + " controls at " + width,
          );
        }
      }
    }
  }
  console.info("Question layout and voice answers passed");
  if (questionsOnly) return;
  await p.setViewportSize({ width: 393, height: 852 });
  await load("still");
  assert.equal(await stage(), "mission");
  await press("Scan the northwest corner of the factory");
  assert.equal(await stage(), "thinking");
  await finish();
  assert.equal((await plan()).kind, "factory");
  await go("mission");
  await press("Scan my entire property");
  await finish();
  assert.equal((await plan()).scan[0].name, "Grounds");
  await go("mission");
  await click("Speak mission");
  assert.equal(await stage(), "listening");
  await p.evaluate('guide.spoken("Scan the house and west barn")');
  await finish();
  assert.equal(await stage(), "outline");
  const original = await plan();
  assert.equal(original.scan.length, 2);
  // Negative fractions end the orthographic scan at the room's cutaway faces.
  assert.ok(await p.evaluate("guide.cloud.every((n,i)=>i%6!==5||n>=0)"));
  assert.ok(await p.evaluate("guide.cloud.some((n,i)=>i%6===1&&n>.8)"));
  assert.equal(original.batteries, 2);
  await click("3D");
  assert.deepEqual(await plan(), original);
  const edge = p.getByLabel(/House, North edge/);
  await edge.press("ArrowDown");
  assert.notDeepEqual(await plan(), original);
  await click("Map");
  const rect = await edge.boundingBox();
  await p.mouse.move(rect.x + 22, rect.y + 22);
  await p.mouse.down();
  await p.mouse.move(rect.x + 22, rect.y + 36, { steps: 3 });
  await p.mouse.up();
  assert.ok((await plan()).scan[0].outline[0][1] > original.scan[0].outline[0][1] + 1);
  await click("Check wires");
  await click("Wires checked");
  const shown = await plan();
  await click("Confirm");
  assert.equal(await p.evaluate("guide.checked()"), true);
  assert.deepEqual(await plan(), shown);
  await click("Edit");
  assert.equal(await p.evaluate("guide.checked()"), false);
  await click("Lower height limit");
  assert.equal((await plan()).heightLimit, 17);
  await click("Avoid Wires");
  await p.getByLabel(/Wires, South edge/).press("ArrowUp");
  assert.equal((await plan()).wireCheck, false);
  assert.deepEqual((await plan()).avoid, original.avoid);
  await p.getByLabel(/Wires, North edge/).press("ArrowUp");
  assert.notDeepEqual((await plan()).avoid, original.avoid);
  await click("Check wires");
  await click("Wires checked");
  await click("Confirm");
  assert.equal((await plan()).heightLimit, 17);
  await go("mission");
  await press("no match");
  await finish();
  await click("Draw edge");
  await click("Review");
  assert.equal((await plan()).scan[0].source, "drawn");
  await go("unclear");
  await click("Walk edge");
  await finish();
  assert.equal((await plan()).scan[0].source, "walked");
  for (const [text, id] of [
    ["yes", "yes"],
    ["No", "no"],
    ["Don’t ask", "mute"],
    ["Not now", "no"],
    ["Scan it too", "yes"],
  ]) {
    await go("question");
    if (text === "yes" || text === "No") await p.evaluate('guide.spoken("' + text + '")');
    else await click(text);
    assert.equal(await answer(), id);
    assert.equal((await plan()).scan.length, id === "yes" ? 3 : 2);
    assert.equal(await p.locator("article").count(), 0);
  }
  await go("question");
  await click("Stop");
  assert.equal(await stage(), "stop");
  assert.equal(await p.locator("article").count(), 0);
  await finish();
  await finish();
  assert.equal(await stage(), "landed");
  assert.match(await p.locator(".missing").innerText(), /House/);
  await go("unanswered");
  await p.locator(".add").click();
  await click("Next battery");
  assert.deepEqual(
    (await plan()).scan.map((a) => a.name),
    ["West barn", "East barn"],
  );
  assert.equal(await p.evaluate("guide.checked()"), false);
  await load("slow&reduce");
  await press("Scan my property");
  assert.ok(await p.evaluate("screens.thinking[4]<=8000"));
  await p.evaluate("draw(start+8000)");
  assert.equal(await stage(), "unclear");
  await load("offline&property&reduce");
  await p.evaluate('show("explore"); draw(start+3000)');
  assert.equal(await p.locator("article").count(), 1);
  await p.evaluate("draw(start+11000)");
  assert.equal(await p.locator("article").count(), 0);
  assert.equal(await answer(), "unanswered");
  assert.equal(await stage(), "explore");
  console.info("Mission planning and landing checks passed");
}
try {
  await checkPrototype();
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
