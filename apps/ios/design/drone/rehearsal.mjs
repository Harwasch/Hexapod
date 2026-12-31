import { fileURLToPath } from "node:url";

// Keep the local fonts on the same origin as the pages in Firefox. No server or network.
const base = "https://hex.test/design/drone/";
const assets = [
  "camera.html",
  "index.html",
  "style.css",
  "mission.css",
  "room.js",
  "places.js",
  "flight.js",
  "flow.js",
  "mission.js",
  "../../App/Fonts/InstrumentSans-Medium.ttf",
  "../../App/Fonts/InstrumentSans-SemiBold.ttf",
];
const files = new Map(
  assets.map((name) => [
    new URL(name, base).pathname,
    fileURLToPath(new URL(name, import.meta.url)),
  ]),
);

export async function rehearsal(page) {
  await page.route("**/*", (route) => {
    const path = files.get(new URL(route.request().url()).pathname);
    return path ? route.fulfill({ path }) : route.abort();
  });
  return (name) => page.goto(new URL(name, base).href);
}
