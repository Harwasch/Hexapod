// Run in apps/home. Build two private copies, open them in the same Chromium and hash
// the full uncompressed canvas pixels. The new reel button is outside the canvases.
import { chromium } from "@playwright/test";
import { execFileSync as run } from "node:child_process";
import { mkdirSync, cpSync, readFileSync, writeFileSync, symlinkSync, existsSync } from "node:fs";
import { join, resolve } from "node:path";

const root = resolve(process.argv[2]);
const before = process.argv[3] || "82945b0fd";
const cases = [
  "factory",
  "warehouse",
  "depot",
  "construction",
  "substation",
  "lumberyard",
  "recovery",
  "farm",
  "store",
  "garden",
  "living",
  "creek",
  ...process.argv.slice(4),
];
const stages = ["scan", "live", "evening", "sim", "mar", "jul", "dec"];

function build(target, old) {
  mkdirSync(target, { recursive: true });
  if (old) {
    const input = run(
      "git",
      [
        "archive",
        before,
        "--",
        "src",
        "functions",
        "models",
        "index.html",
        "video.html",
        "404.html",
        "public",
        "vite.config.js",
        "package.json",
      ],
      { maxBuffer: 90e6 },
    );
    run("tar", ["-x", "-C", target], { input });
  } else
    for (const file of [
      "src",
      "functions",
      "models",
      "index.html",
      "video.html",
      "404.html",
      "public",
      "vite.config.js",
      "package.json",
    ])
      cpSync(file, join(target, file), { recursive: true });
  if (!existsSync(join(target, "node_modules")))
    symlinkSync(resolve("node_modules"), join(target, "node_modules"), "dir");
  const path = join(target, "src/site.js");
  // Stop automatic ticking. Advance the production frame explicitly, with all
  // required files ready and the same simulated time in both builds.
  writeFileSync(
    path,
    readFileSync(path, "utf8").replaceAll("requestAnimationFrame(frame)", "void 0") +
      `
  window.sample=async function(name){
    if(name!==W.name) {
      show(name);
      while(W.name!==name) await new Promise(ok=>setTimeout(ok,12));
    }
    for(const n of ["dec","eve","jul","mar","drone","sim","bots"])await load(n);
    if(air.preparing)await air.preparing;
    while(hero.preparing) await new Promise(ok=>setTimeout(ok,10));
    const rows=[];
    const grab=async(v)=>{
      const el=v.el;
      el.scrollIntoView({block:"center",behavior:"instant"});
      for(const view of views)view.on=view===v;
      frame(16000);
      const pixels=v.ctx.getImageData(0,0,el.width,el.height).data;
      let count=0;
      for(let i=3;i<pixels.length;i+=4)if(pixels[i])count++;
      if(count<1000) throw Error("undrawn "+name+" "+el.id);
      rows.push([el.width,el.height,count,Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",pixels))).join("-")]);
    };
    await grab(hero);
    await grab(lv);
    twin.eve=1;
    await grab(lv);
    await grab(sim);
    for(let i=0;i<3;i++){
      when.value=i;
      await grab(time);
    }
    return rows;
  };`,
  );
  run(resolve("node_modules/.bin/vite"), ["build"], { cwd: target, stdio: "pipe" });
}

const b = await chromium.launch({
  args: [
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--ignore-gpu-blocklist",
  ],
});
async function runPage(label) {
  const dir = join(root, label);
  build(dir, label === "base");
  const p = await b.newPage({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    reducedMotion: "reduce",
  });
  p.on("pageerror", (e) => console.error(e));
  await p.route("**/*", (r) => {
    const url = new URL(r.request().url());
    if (url.origin !== "http://127.0.0.1:5298") return r.abort();
    return r.fulfill({
      path: join(dir, "dist", url.pathname === "/" ? "index.html" : url.pathname),
    });
  });
  await p.goto("http://127.0.0.1:5298/");
  await p.waitForFunction(() => window.sample);
  await p.evaluate(() => document.fonts.ready);
  const frames = {};
  for (const key of cases) {
    frames[key] = await p.evaluate((key) => window.sample(key), key);
    console.info(label, key, frames[key].map((q) => q[2]).join(","));
    writeFileSync(join(root, label + ".json"), JSON.stringify(frames));
  }
  await p.close();
  return frames;
}
try {
  const a = await runPage("base"),
    c = await runPage("current");
  const table = ["place\t" + stages.join("\t")];
  let failed = 0;
  for (const key of cases) {
    const row = stages.map((stage, i) => {
      if (JSON.stringify(a[key][i]) === JSON.stringify(c[key][i])) return "identical";
      failed++;
      return "different";
    });
    table.push(key + "\t" + row.join("\t"));
  }
  writeFileSync(join(root, "pixels.tsv"), table.join("\n") + "\n");
  console.info(table.join("\n"));
  if (failed) throw Error(failed + " changed captures");
} finally {
  await b.close();
}
