import { firefox } from "../../../web/node_modules/@playwright/test/index.mjs";
import { fileURLToPath } from "node:url";

export const states = ["explore", "question", "paused", "tap", "home", "lost", "refused"];
export const sizes = [
  [393, 852],
  [320, 568],
  [440, 956],
];
const base = "https://hex.test/design/drone/";
const files = new Map(
  [
    "screen.html",
    "glide.html",
    "glide.js",
    "glide.css",
    "glide-camera.jpg",
    "glide-room.jpg",
    "screen.js",
    "screen.css",
    "style.css",
    "flight.js",
    "lens.png",
    "partial.png",
    "cutaway.png",
    "../../App/Fonts/InstrumentSans-Medium.ttf",
    "../../App/Fonts/InstrumentSans-SemiBold.ttf",
  ].map((file) => [new URL(file, base).pathname, fileURLToPath(new URL(file, import.meta.url))]),
);
export async function preview(run) {
  const browser = await firefox.launch({
    firefoxUserPrefs: { "layers.acceleration.disabled": true },
  });
  try {
    const page = await browser.newPage({ deviceScaleFactor: 2, reducedMotion: "reduce" });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (route) => {
      const path = files.get(new URL(route.request().url()).pathname);
      return path ? route.fulfill({ path }) : route.abort();
    });
    async function open(screen, [width, height], state, large = false, web = false, extra = "") {
      await page.setViewportSize({ width, height });
      const url =
        base +
        (screen === "a2" ? "glide.html" : "screen.html") +
        "?still&screen=" +
        screen +
        (web ? "&web" : "") +
        (large ? "&large" : "") +
        extra +
        "#" +
        state;
      if (page.url() === url) await page.reload();
      else await page.goto(url);
      await page.evaluate(async () => {
        await document.fonts.ready;
        await Promise.all([...document.images].map((i) => i.decode()));
        window.dispatchEvent(new Event("resize"));
      });
      if (errors.length) throw Error(errors.join("\n"));
    }
    await run(page, open);
    if (errors.length) throw Error(errors.join("\n"));
  } finally {
    await browser.close();
  }
}
