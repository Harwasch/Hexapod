// node tools/bench/instant.mjs [--cpu] [--loopback] [--room [--adaptive]]
// Build the same receiver for Chromium and the single-pixel CPU reference.
// Neither mode needs a server, a phone, a credential or a production room.
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, openSync, readFileSync, closeSync } from "node:fs";
import { tmpdir } from "node:os";
import { createRequire } from "node:module";
import { dirname, resolve } from "node:path";
import { runInThisContext } from "node:vm";

const web = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const { build } = await import(web.resolve("vite"));
const room = process.argv.includes("--room");
function output(dir, name, cmd, args) {
  const path = resolve(dir, name);
  const fd = openSync(path, "w");
  try {
    execFileSync(cmd, args, { stdio: ["ignore", fd, "inherit"] });
  } finally {
    closeSync(fd);
  }
  return readFileSync(path, "utf8");
}
async function compile(before) {
  const [bundle] = await build({
    plugins: before
      ? [
          {
            name: "instant-baseline",
            load(id) {
              const path = id.split("/apps/web/src/scene/layers/")[1];
              if (path === "mesh.ts" || path === "real.ts")
                return output(before, path, "git", [
                  "show",
                  "a2248bbfe:apps/web/src/scene/layers/" + path,
                ]);
            },
          },
        ]
      : [],
    configFile: false,
    logLevel: "error",
    resolve: {
      alias: [
        { find: /^three$/, replacement: resolve(dirname(web.resolve("three")), "three.module.js") },
      ],
    },
    build: {
      lib: {
        entry: resolve(import.meta.dirname, room ? "instant-area.mjs" : "instant-render.mjs"),
        name: "Instant",
        formats: ["iife"],
      },
      write: false,
      minify: false,
    },
  });
  return bundle.output[0].code;
}
const script = await compile();
const cpu = room || process.argv.includes("--cpu");
const loopback = process.argv.includes("--loopback");
// Reuse the JPEG codec in the pinned Playwright installation.
const playwright = createRequire(web.resolve("@playwright/test"));
const core = createRequire(playwright.resolve("playwright"));
const { jpegjs } = core(resolve(dirname(core.resolve("playwright-core")), "lib/utilsBundle.js"));
const photos = [
  [230, 40, 20],
  [20, 210, 40],
].map(([r, g, b]) => {
  const data = Buffer.alloc(320 * 240 * 4);
  for (let i = 0; i < data.length; i += 4) data.set([r, g, b, 255], i);
  return jpegjs.encode({ width: 320, height: 240, data }, 55).data.toString("base64");
});
const options = { cpu, loopback, photos };
let result;
if (cpu) {
  globalThis.createImageBitmap = async (blob) => ({
    ...jpegjs.decode(Buffer.from(await blob.arrayBuffer())),
    close() {
      this.data = null;
    },
  });
  const bench = runInThisContext(script + "\nInstant");
  if (room) {
    const dir = mkdtempSync(resolve(tmpdir(), "instant-"));
    try {
      const adaptive = process.argv.includes("--adaptive");
      const src = resolve(import.meta.dirname, "../../apps/ios/Modules/LiveLink/Sources/LiveLink");
      const binary = resolve(dir, "room");
      execFileSync(
        "swiftc",
        [
          "-j",
          "2",
          ...["LiveLink", "MeshSchedule", "MeshRate", "CoarseMesh", "PreviewAdmission"].map(
            (name) => resolve(src, name + ".swift"),
          ),
          resolve(import.meta.dirname, "instant-room.swift"),
          "-o",
          binary,
        ],
        { stdio: "inherit" },
      );
      const traces = JSON.parse(output(dir, "trace.json", binary, process.argv.slice(2)));
      const projections = [160, 640].map((width) => {
        const height = (width * 3) / 4;
        return jpegjs
          .encode({ width, height, data: Buffer.alloc(width * height * 4, 190) }, 88)
          .data.toString("base64");
      });
      const baseline = adaptive ? bench : runInThisContext((await compile(dir)) + "\nInstant");
      result = {
        simulated: true,
        adaptive,
        chunks: 95,
        before: await baseline.measure(traces.before, projections, loopback),
        after: await bench.measure(traces.after, projections, loopback),
      };
      if (adaptive) {
        const live = resolve(import.meta.dirname, "../live");
        for (const pass of ["before", "after"]) {
          const raw = execFileSync(
            "uv",
            [
              "run",
              "python",
              resolve(import.meta.dirname, "instant-worker.py"),
              resolve(dir, "trace.json"),
              pass,
            ],
            {
              cwd: live,
              env: { ...process.env, PYTHONPATH: live },
              stdio: ["ignore", "pipe", "inherit"],
              timeout: 30000,
            },
          );
          const { batchWrite, receiptToSave } = JSON.parse(raw);
          result[pass].workerSQLite = {
            batchWrite: bench.summary(batchWrite),
            receiptToSave: bench.summary(receiptToSave),
          };
        }
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  } else result = await bench.simulate(options);
} else {
  const browser = await web("@playwright/test").chromium.launch({
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
  });
  try {
    const page = await browser.newPage();
    await page.addScriptTag({ content: script });
    result = await page.evaluate((opts) => globalThis.Instant.simulate(opts), options);
  } finally {
    await browser.close();
  }
}
console.info(JSON.stringify({ cpu, loopback, ...result }, null, 2));
