// Run from the repository root with node apps/web/src/account/testing/build-review.mjs.
// No app configuration, server, credentials or scene entry are used by this build.
import { build } from "vite";
import { format } from "prettier";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { gzipSync } from "node:zlib";

const here = import.meta.dirname;
const web = resolve(here, "../../..");
const destination = resolve(web, "../../docs/design/account-screens");
const file = (name) => readFile(resolve(web, name), "utf8");
const screens = {
  account: ["Account", "suspended"],
  security: [
    "Security",
    "empty",
    "email",
    "password",
    "enroll",
    "codes",
    "saved",
    "revoke",
    "no-recovery",
  ],
  team: [
    "Team",
    "empty",
    "owners",
    "suspended",
    "remove",
    "links",
    "shorten",
    "transfer",
    "stale",
    "delete",
  ],
  privacy: ["Privacy", "empty", "preparing", "delete", "support", "retention", "blocked"],
  plan: ["Plan", "empty", "late", "suspended"],
  activity: ["Activity", "empty", "filters", "detail"],
  share: [
    "Share place",
    "empty",
    "no-links",
    "issued",
    "revoke",
    "unshared",
    "limit-7",
    "limit-30",
    "limit-90",
    "limit-365",
  ],
  organization: ["Choose organization", "empty", "pending", "restore"],
  invite: ["Accept invite", "empty", "guest"],
  link: ["Shared place", "empty", "preview"],
  deletion: ["Cancel deletion"],
  challenge: ["Two-step sign-in", "backup"],
  terms: ["New terms"],
};
const result = await build({
  configFile: false,
  envDir: false,
  root: web,
  publicDir: false,
  logLevel: "error",
  resolve: {
    alias: [
      {
        find: /^\.\.\/scene\/(account|AccountMenu|cardCache|prefetch)$/,
        replacement: resolve(here, "identity.ts"),
      },
    ],
  },
  define: { "import.meta.env.VITE_API_BASE_URL": '""', "process.env.NODE_ENV": '"production"' },
  build: {
    write: false,
    lib: { entry: resolve(here, "review.tsx"), name: "Review", formats: ["iife"] },
    minify: true,
    cssMinify: true,
    assetsInlineLimit: 0,
  },
});
const output = [result].flat().flatMap((r) => r.output);
const js = output.find((o) => o.type === "chunk").code;
const css = output.find((o) => o.fileName.endsWith(".css")).source;
const font = (await readFile(resolve(web, "public/fonts/instrument-sans-v4-latin.woff2"))).toString(
  "base64",
);
const style = css.replaceAll(
  "/fonts/instrument-sans-v4-latin.woff2",
  "data:font/woff2;base64," + font,
);
if (!style.includes("base64,") || output.filter((o) => o.type === "chunk").length !== 1)
  throw Error("Review must be self-contained");
const licenses = await Promise.all(
  [
    "public/fonts/OFL-InstrumentSans.txt",
    ...["react", "react-dom", "lucide-react", "uqr"].map(
      (pkg) => "node_modules/" + pkg + "/LICENSE",
    ),
  ].map(file),
);
const frame =
  '<!doctype html><html lang="en"><meta charset="utf-8"><title>Teloverse</title><style>' +
  style +
  'body{margin:0;background:#0e0f0f;color:#f5f4f0}#test{height:100dvh;display:grid;place-items:center}.account-sign-in{padding:16px;border:none;border-radius:999px}</style><body><div id="test"></div><script>' +
  js.replaceAll("</script", "<\\/script") +
  "</script></body></html>";
const packed = gzipSync(frame, { level: 9 }).toString("base64");

// The switcher stays outside the preview so modal focus and the phone viewport are real.
function switcher(catalog) {
  const controls = document.querySelector("form");
  const field = (name) => controls.elements.namedItem(name);
  const screen = field("screen"),
    state = field("state"),
    role = field("role"),
    width = field("width");
  const host = document.querySelector("main");
  const frame = document.querySelector("iframe");
  const upper = (value) => value[0].toUpperCase() + value.slice(1).replaceAll("-", " ");
  const add = (input, values) =>
    input.replaceChildren(...values.map((value) => new Option(upper(value), value)));
  const managers = ["team", "plan", "activity"];
  function choices() {
    const previous = screen.value;
    screen.replaceChildren(
      ...Object.entries(catalog)
        .filter(
          ([key]) =>
            !(
              (managers.includes(key) && ["viewer", "editor"].includes(role.value)) ||
              (key === "share" && role.value === "viewer")
            ),
        )
        .map(([key, [name]]) => new Option(name, key)),
    );
    if (Array.from(screen.options).some((o) => o.value === previous)) screen.value = previous;
    const special = catalog[screen.value].slice(1).filter((key) => {
      if (
        role.value !== "owner" &&
        ((screen.value === "team" &&
          ["owners", "links", "transfer", "stale", "delete", "shorten"].includes(key)) ||
          ["retention", "no-recovery"].includes(key))
      )
        return false;
      return !(key === "support" && ["editor", "viewer"].includes(role.value));
    });
    add(state, ["ready", "loading", "error", "offline", ...special]);
  }
  function resize() {
    const w = Number(width.value) || host.clientWidth;
    const ratio = Math.min(1, host.clientWidth / w);
    frame.style.width = w + "px";
    frame.style.height = Math.floor(host.clientHeight / ratio) + "px";
    frame.style.transform = "translateX(-50%) scale(" + ratio + ")";
  }
  async function start() {
    const bytes = Uint8Array.from(
      atob(document.getElementById("payload").textContent.trim()),
      (c) => c.charCodeAt(0),
    );
    const doc = await new Response(
      new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip")),
    ).text();
    function render() {
      const config = JSON.stringify({
        screen: screen.value,
        heading: catalog[screen.value][0],
        role: role.value,
        state: state.value,
      });
      frame.srcdoc = doc.replace(
        "<body>",
        '<body data-preview="' + encodeURIComponent(config) + '">',
      );
      resize();
    }
    controls.onchange = (event) => {
      if (event.target === width) {
        resize();
        return;
      }
      if (event.target !== state) choices();
      render();
    };
    controls.onsubmit = (event) => {
      event.preventDefault();
      render();
    };
    window.addEventListener("resize", resize);
    choices();
    render();
  }
  void start();
}
const page = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src 'self' about:; connect-src 'none'; img-src data: blob:; font-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Teloverse · Account review</title>
<style>
*{box-sizing:border-box}body{margin:0;display:flex;flex-direction:column;height:100dvh;background:#222525;color:#dfe1de;color-scheme:dark;font:13px system-ui}
form{display:flex;align-items:center;justify-content:center;gap:6px;flex-wrap:wrap;padding:6px 8px;border-bottom:1px solid #303434;background:#191b1b}
select,button{font:inherit;min-height:44px;padding:0 9px;background:transparent;color:inherit;border:none;border-radius:8px;cursor:pointer}
option{background:#191b1b}select:hover,button:hover{background:#303434}main{position:relative;overflow:hidden;flex:auto}iframe{position:absolute;left:50%;top:0;transform-origin:top center;border:none;background:#0e0f0f}span{font-size:12px;color:#a7aca8;margin:0 10px}
@media(max-width:680px){form{display:grid;grid-template-columns:minmax(0,1fr) 28% 20%;gap:0;padding:2px}span{display:block;margin:0 0 0 8px}select,button{font-size:12px;padding:0 4px;width:100%} select[name=screen]{grid-area:1/1}select[name=state]{grid-area:1/2}span{grid-area:1/3;margin:0;text-align:center;font-size:11px}}
</style>
</head>
<body>
<form aria-label="Review"><span>Simulated</span><select name="screen" aria-label="Screen"></select><select name="state" aria-label="State"></select><select name="role" aria-label="Role">${["owner", "admin", "editor", "viewer"].map((r) => `<option value="${r}">${r[0].toUpperCase() + r.slice(1)}</option>`).join("")}</select><select name="width" aria-label="Width"><option value="0">Fit</option><option>360</option><option>390</option><option>1440</option></select><button>Reset</button></form>
<main><iframe title="Account preview"></iframe></main>
<script type="application/octet-stream" id="payload">${packed}</script>
<script>(${switcher.toString()})(${JSON.stringify(screens)})</script>
<!-- ${licenses
  .join("\n")
  .replaceAll("--", "—")
  .replace(/[ \t]+$/gm, "")} -->
</body></html>`;
await mkdir(destination, { recursive: true });
await writeFile(
  resolve(destination, "account-screens.html"),
  await format(page, { parser: "html", printWidth: 100 }),
);
