// Run with node apps/web/src/account/testing/check-review.mjs --trace off [--pictures] [--webkit].
import { chromium, webkit } from "@playwright/test";
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { format } from "prettier";
const folder = resolve(import.meta.dirname, "../../../../../docs/design/account-screens");
const file = pathToFileURL(resolve(folder, "account-screens.html")).href;
const capture = process.argv.includes("--pictures");
const safari = process.argv.includes("--webkit");
const browser = await (safari ? webkit : chromium).launch({
  executablePath: safari ? undefined : process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
});
const cases = [];
const errors = [];
let total = 0;
try {
  const context = await browser.newContext({
    // WebKit blocks file navigation itself in offline mode. Deny HTTP(S) before loading.
    offline: !safari,
    deviceScaleFactor: 2,
    locale: "en-US",
    timezoneId: "UTC",
    reducedMotion: "reduce",
  });
  await context.route(/^https?:/, async (route) => {
    errors.push("Network request from preview");
    await route.abort();
  });
  const page = await context.newPage();
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (req) => {
    if (req.url() !== file) errors.push(req.resourceType());
  });
  page.setDefaultTimeout(12000);
  await page.goto(file);
  const select = (name) => page.locator("select[name=" + name + "]");
  const frame = page.frameLocator("iframe");
  const show = async (key, state = "ready", role = "owner") => {
    if ((await select("role").inputValue()) !== role) await select("role").selectOption(role);
    if ((await select("screen").inputValue()) !== key) await select("screen").selectOption(key);
    if ((await select("state").inputValue()) !== state) await select("state").selectOption(state);
    const id = [key, state, role].join("-");
    await frame.locator('html[data-ready="' + id + '"],html[data-ready="error"]').waitFor();
    assert.equal(await frame.locator("html").getAttribute("data-ready"), id);
  };
  await frame.locator("html[data-ready]").waitFor();
  const choices = (name) =>
    select(name)
      .locator("option")
      .evaluateAll((options) => options.map((o) => o.value));
  for (const key of await choices("screen")) {
    await select("screen").selectOption(key);
    const title = await select("screen").locator("option:checked").textContent();
    for (const state of await choices("state")) cases.push({ key, state, role: "owner", title });
    const roles = {
      account: ["viewer", "editor", "admin"],
      team: ["admin"],
      privacy: ["admin", "viewer"],
    };
    for (const role of roles[key] ?? []) cases.push({ key, state: "ready", role, title });
  }
  const dims = new Map();
  for (const width of [360, 390, 1440]) {
    await page.setViewportSize({ width, height: width === 1440 ? 957 : 950 });
    await page.reload();
    await frame.locator("html[data-ready]").waitFor();
    const top = (await page.locator("iframe").boundingBox()).y;
    const basic = width === 1440 ? 900 : 844;
    let previous = 0;
    for (const { key, title, state, role } of cases) {
      if (width === 360 && (role !== "owner" || state !== "ready")) continue;
      const name = [key, role === "owner" ? state : role, width].join("-");
      if (process.env.ONLY && !process.env.ONLY.split(",").some((k) => k === key || k === name))
        continue;
      console.info(name);
      await show(key, state, role);
      assert.equal((await page.locator("iframe").boundingBox()).y, top);
      const info = await frame.locator("html").evaluate(async (el) => {
        await el.ownerDocument.fonts.ready;
        const root = el.ownerDocument;
        const view = root.defaultView;
        const dialog = root.querySelector(".tv-page");
        const nav = root.querySelector("nav");
        const title = root.querySelector("h1");
        const issues = [];
        if (dialog.scrollWidth > dialog.clientWidth) issues.push("overflow");
        if (root.querySelectorAll("dialog .tv-main").length > 1) issues.push("two primary buttons");
        for (const c of root.querySelectorAll("dialog :is(button,summary,input,a,select)")) {
          const r = c.getBoundingClientRect();
          if (!r.width) continue;
          if (r.height < 44 || r.width < 44 || r.left < 0 || r.right > view.innerWidth)
            issues.push(c.tagName + " " + r.width + " × " + r.height);
        }
        for (const button of root.querySelectorAll(
          ".tv-panel > button:not(.tv-main,.tv-toggle,.tv-row),.tv-row > button:last-child,.tv-row > button:has(+ button)",
        )) {
          const r = button.getBoundingClientRect();
          if (!r.width) continue;
          const text = Array.from(button.childNodes).find(
            (n) => n.nodeType === 3 && n.textContent.trim(),
          );
          if (!text) continue;
          const range = root.createRange();
          range.selectNodeContents(text);
          const line = range.getBoundingClientRect();
          const parent = button.parentElement.getBoundingClientRect();
          if (button.matches(".tv-panel > button") && line.left !== parent.left)
            issues.push("left edge " + button.textContent);
          if (button.matches(".tv-row > button:last-child") && line.right !== parent.right)
            issues.push("right edge " + button.textContent);
          if (
            button.matches(".tv-row > button:has(+ button)") &&
            view.innerWidth < 800 &&
            line.left !== parent.left
          )
            issues.push("left row " + button.textContent);
        }
        if (view.location.hash) issues.push("fragment");
        if (!root.fonts.check('500 15px "Instrument Sans"')) issues.push("font");
        return {
          heading: title.textContent,
          width: view.innerWidth,
          height: Math.ceil(root.querySelector(".tv-frame").getBoundingClientRect().height),
          titleY: title.getBoundingClientRect().top,
          navY: nav?.getBoundingClientRect().top,
          issues,
        };
      });
      assert.equal(info.heading, title);
      assert.equal(info.width, width);
      if (info.issues.length) errors.push(name + " " + info.issues.join(", "));
      if (width === 1440 && info.navY !== undefined) {
        assert.equal(info.titleY, 144);
        assert.equal(info.navY, 144);
      }
      if (width === 360) {
        assert.ok((await frame.locator(".tv-page").ariaSnapshot()).includes(title));
        assert.ok(await frame.locator("h1").evaluate((h) => h === h.ownerDocument.activeElement));
      }
      total++;
      if (width !== 360 && capture) {
        const height = Math.max(basic, info.height);
        if (height !== previous) await page.setViewportSize({ width, height: top + height });
        previous = height;
        const data = await page.screenshot({
          animations: "disabled",
          clip: { x: 0, y: top, width, height },
        });
        assert.equal(data.readUInt32BE(16), width * 2);
        assert.equal(data.readUInt32BE(20), height * 2);
        assert.ok(data.length < 400000);
        await writeFile(resolve(folder, name + ".png"), data);
        dims.set(name, [width, height]);
      }
    }
  }
  if (!process.env.ONLY) {
    await select("width").selectOption("390");
    await show("account", "ready", "viewer");
    assert.equal(await frame.getByText("Team", { exact: true }).count(), 0);
    assert.equal(
      await frame.locator("body").evaluate((b) => b.ownerDocument.defaultView.innerWidth),
      390,
    );
    await frame.getByRole("button", { name: "Privacy", exact: true }).click();
    await frame.getByRole("switch", { name: "Recording" }).click();
    await frame.locator('[role="switch"][aria-checked="false"]').first().waitFor();
    await show("security", "codes");
    await frame.getByRole("button", { name: "Copy", exact: true }).click();
    await frame.getByText("Copied", { exact: true }).waitFor();
    await frame.getByRole("checkbox").check();
    await frame.getByRole("button", { name: "Done", exact: true }).click();
    await frame.getByText("Turn off", { exact: true }).waitFor();
    await show("team", "delete");
    await frame
      .getByRole("alertdialog")
      .getByRole("button", { name: "Delete organization" })
      .click();
    await frame.getByRole("button", { name: "Account", exact: true }).click();
    await frame.getByRole("button", { name: "Personal Owner" }).click();
    await frame.getByRole("button", { name: "Cancel deletion" }).click();
    await frame.getByRole("button", { name: "Restore" }).click();
    await frame.getByRole("button", { name: "Lake Studio Owner" }).waitFor();
    await show("team", "transfer");
    await frame.getByRole("alertdialog").getByRole("button", { name: "Transfer" }).click();
    await frame.getByText("Members", { exact: true }).waitFor();
    await frame.getByLabel("Role for Sky Lane").waitFor();
    assert.equal(await frame.getByText("Delete organization", { exact: true }).count(), 0);
    await show("privacy", "delete");
    await frame.getByRole("alertdialog").getByRole("button", { name: "Delete account" }).click();
    await frame.getByRole("button", { name: "Keep account" }).click();
    await frame.getByRole("button", { name: "Account", exact: true }).waitFor();
    await show("invite", "guest");
    await frame.getByRole("button", { name: "Sign in", exact: true }).click();
    await frame.getByRole("button", { name: "Accept", exact: true }).click();
    await frame.getByRole("button", { name: "Account", exact: true }).waitFor();
    await show("terms");
    await frame.getByLabel("Accept Terms").check();
    await frame.getByLabel("Accept Privacy").check();
    await frame.getByRole("button", { name: "Accept", exact: true }).click();
    await frame.getByRole("button", { name: "Account", exact: true }).waitFor();
    await show("share", "issued");
    await frame.getByRole("button", { name: "Copy link" }).click();
    await frame.getByText("Copied", { exact: true }).waitFor();
    await show("challenge");
    await frame.getByLabel("App code").fill("123456");
    await frame.getByRole("button", { name: "Verify" }).click();
    await frame.getByRole("button", { name: "Account", exact: true }).waitFor();
  }
  assert.deepEqual(errors, []);
  console.info(total + " review cases passed, zero network requests");
  if (capture && !process.env.ONLY) {
    let toc = "",
      content = "";
    for (const { key, title, state, role } of cases) {
      const label = role === "owner" ? state : role;
      if (label === "ready") {
        toc += '<a href="#' + key + '">' + title + "</a>";
        content += '<h2 id="' + key + '">' + title + ' <a href="#top">↑</a></h2>';
      }
      content +=
        "<h3>" + label[0].toUpperCase() + label.slice(1).replaceAll("-", " ") + "</h3><section>";
      for (const width of [390, 1440]) {
        const name = [key, label, width].join("-");
        const [, h] = dims.get(name);
        content +=
          '<a href="' +
          name +
          '.png"><img src="' +
          name +
          '.png" loading="lazy" width="' +
          width +
          '" height="' +
          h +
          '" alt="' +
          title +
          " " +
          label +
          " " +
          width +
          '"></a>';
      }
      content += "</section>";
    }
    const html =
      '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Teloverse · Account screens</title><style>body{background:#0e0f0f;color:#f5f4f0;font:500 16px system-ui;max-width:1400px;margin:auto;padding:3vw}nav{display:flex;flex-wrap:wrap;gap:16px;margin-top:36px}a{color:inherit;text-underline-offset:4px}h2{font-size:32px;margin-top:80px;border-top:1px solid #2d3030;padding-top:30px}h3{color:#a7aca8}section{display:grid;grid-template-columns:25fr 75fr;gap:14px;align-items:start;margin-bottom:32px}img{width:100%;height:auto;border:1px solid #2d3030} @media(max-width:640px){section{display:block}}</style></head><body><h1 id="top">Teloverse</h1><a href="account-screens.html">Interactive preview</a> · Simulated<nav>' +
      toc +
      "</nav>" +
      content +
      "</body></html>";
    await writeFile(
      resolve(folder, "index.html"),
      await format(html, { parser: "html", printWidth: 100 }),
    );
  }
} finally {
  await browser.close();
}
