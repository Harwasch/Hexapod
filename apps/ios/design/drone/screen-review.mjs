import { mkdir, stat } from "node:fs/promises";
import { createRequire } from "node:module";
import { preview, states, sizes } from "./screen-preview.mjs";
import { print } from "./print.mjs";

const test = createRequire(
  import.meta.resolve("../../../web/node_modules/@playwright/test/index.mjs"),
);
const playwright = createRequire(test.resolve("playwright"));
const { PNG } = playwright("playwright-core/lib/utilsBundle");
const out = new URL("flight-screen/", import.meta.url);
if (process.argv.includes("--bake")) await (await import("./sitting-room.mjs")).bake();
let bytes = 0;
async function save(page, file) {
  const path = new URL(file + ".png", out);
  const { width, height, data } = PNG.sync.read(await page.screenshot({ animations: "disabled" }));
  await print(path, width, height, data);
  bytes += (await stat(path)).size;
}
await preview(async (page, open) => {
  for (const dir of ["a", "b"]) {
    await mkdir(new URL(dir + "/", out), { recursive: true });
    const shots = [];
    async function take(name, size, id, large = false, site = false) {
      await open(dir, size, id, large, site);
      const file = dir + "/" + name;
      await save(page, file);
      shots.push(file);
    }
    for (const state of states) await take(state, sizes[0], state);
    await take("web-phone", [390, 844], "question", false, true);
    for (const state of ["explore", "question", "tap"])
      await take("large-" + state, sizes[1], state, true);
    await take("web-desktop", [1280, 800], "question", false, true);
    // Four phones per row. Keep the enlarged type at the same scale below.
    await page.route("**/proof/*.png", (route) =>
      route.fulfill({
        path: new URL(dir + "/" + new URL(route.request().url()).pathname.split("/").pop(), out)
          .pathname,
      }),
    );
    await page.setViewportSize({ width: 1024, height: 1360 });
    await page.setContent(`<style>
      @font-face{font-family:Instrument;src:url(../../App/Fonts/InstrumentSans-SemiBold.ttf)}
      body{margin:0;padding:12px 20px;background:#282b2b;color:#f5f4f0;font:16px Instrument}
      div{display:flex;justify-content:space-between;margin-top:11px;align-items:center}
      img{width:225px;border-radius:10px}
      div:last-child img{width:150px} div:last-child img:last-child{width:474px}
    </style>${dir === "a" ? "A · Glide" : "B · Pair"}
    ${[0, 4, 8]
      .map(
        (i) =>
          "<div>" +
          shots
            .slice(i, i + 4)
            .map((file) => '<img src="/proof/' + file.split("/")[1] + '.png">')
            .join("") +
          "</div>",
      )
      .join("")}`);
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all([...document.images].map((i) => i.decode()));
    });
    await save(page, dir);
    await page.unroute("**/proof/*.png");
    console.log(dir, shots.length, "screens and sheet", bytes, "bytes so far");
  }
});
if (bytes >= 15_000_000) throw Error("Proofs exceed 15 MB");
