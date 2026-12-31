import "../../../scripts/test_loopback/network.mjs";
// Standalone Playwright run on one loopback port. The API never exposes a test route.
import { spawn } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { createServer, request } from "node:http";
import { createInterface } from "node:readline";
import { existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";
import { createServer as vite } from "vite";
import { chromium, webkit, expect } from "@playwright/test";
import { makeSender } from "../../auth/mail.mjs";
import { dispatch } from "../../auth/service.mjs";

const url = new URL(process.env.AUTH_TEST_DATABASE_URL);
const port = Number(process.env.E2E_PORT);
if (
  url.hostname !== "127.0.0.1" ||
  !url.pathname.startsWith("/signin_test_") ||
  !port ||
  url.password
)
  throw Error("Disposable loopback database required");
const origin = "http://127.0.0.1:" + port;
const socketPath = join(process.env.TMPDIR, "api-" + process.pid + ".sock");
const api = spawn(".venv/bin/python", ["-m", "tests.account_journey"], {
  cwd: "../api",
  env: {
    ...process.env,
    JOURNEY_SOCKET: socketPath,
    DATABASE_URL: url.href.replace("postgresql:", "postgresql+psycopg:"),
  },
  stdio: ["ignore", "ignore", "inherit", "pipe"],
});
const channel = api.stdio[3];
const messages = new Map();
createInterface({ input: channel }).on("line", (line) => {
  const [key, value] = JSON.parse(line);
  messages.set(key, value);
});
async function take(key) {
  for (let i = 0; i < 200; i++) {
    if (messages.has(key)) {
      const value = messages.get(key);
      messages.delete(key);
      return value;
    }
    await delay(50);
  }
  throw Error("Delivery missing");
}
url.username = "signin_runtime";
const config = {
  AUTH_ORIGIN: origin,
  AUTH_SELF_HOSTED: "true",
  AUTH_DATABASE_URL: url.href,
  AUTH_SECRET: randomBytes(32).toString("hex"),
  AUTH_MAIL: "console",
};
const deliver = makeSender(config);
const app = await vite({
  configFile: false,
  envDir: false,
  resolve: { alias: { "@": resolve("src") } },
  define: {
    "import.meta.env.VITE_ORGANIZATIONS": '"true"',
    "import.meta.env.VITE_AUTH_SELF_HOSTED": '"true"',
    "import.meta.env.VITE_BILLING": '"test"',
    "import.meta.env.VITE_API_BASE_URL": '""',
  },
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { entries: ["scene.html"] },
});
let visitNumber = 0;
const server = createServer(async (req, res) => {
  if (req.url.startsWith("/api/")) {
    req.headers["x-journey-client"] = "192.0.2." + String(visitNumber);
    const upstream = request(
      { socketPath, path: req.url, method: req.method, headers: req.headers },
      (reply) => {
        res.writeHead(reply.statusCode, reply.headers);
        reply.pipe(res);
      },
    );
    upstream.on("error", () => {
      res.writeHead(503);
      res.end();
    });
    req.pipe(upstream);
  } else if (req.url.startsWith("/auth/")) {
    const r = await dispatch(
      new Request(origin + req.url, {
        headers: req.headers,
        method: req.method,
        body: req.method === "POST" ? req : undefined,
        duplex: "half",
      }),
      config,
      {
        ip: "192.0.2." + String(visitNumber),
        send: async (message) => {
          await deliver(message);
          messages.set(message.email, message.otp);
        },
      },
    );
    res.writeHead(r.status, {
      ...Object.fromEntries(r.headers),
      "set-cookie": r.headers.getSetCookie(),
    });
    res.end(Buffer.from(await r.arrayBuffer()));
  } else {
    if (req.url === "/") req.url = "/scene.html";
    app.middlewares(req, res);
  }
});
const button = (page, name) => page.getByRole("button", { name, exact: true });
async function signIn(page, email) {
  await page.getByLabel("Email", { exact: true }).fill(email);
  await button(page, "Email me a code").click();
  await page.getByLabel("Code", { exact: true }).fill(await take(email));
  await button(page, "Sign in").click();
  await button(page, "I'm 18 or older").click();
}
async function visit(browser, width) {
  visitNumber++;
  const viewport = { width, height: 900 };
  const page = await browser.newPage({ viewport });
  await local(page.context());
  await page.goto(origin + "/scene.html");
  await page.getByRole("heading", { name: "Sign in" }).waitFor();
  const capture = await page.evaluate(async () => {
    const { startGuest } = await import("/src/scene/guest.ts");
    const guest = await startGuest();
    async function post(path, key, body) {
      const r = await fetch("/api/v1/" + path, {
        method: "POST",
        headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw Error("Recording refused " + r.status);
      return r.json();
    }
    const path = "places/" + guest.placeId + "/browser-camera";
    const camera = await post(path, guest.key, { device: crypto.randomUUID().replaceAll("-", "") });
    const recording = await post(path + "/" + camera.sensorId + "/recordings", guest.key, {
      startedAt: new Date().toISOString(),
      durationS: 12,
    });
    await post("captures/" + recording.captureId + "/files", recording.token, {
      filename: "recording.mp4",
      contentType: "video/mp4",
      bytes: 10,
    });
    return { id: recording.captureId, place: guest.placeId };
  });
  channel.write(JSON.stringify(["finish", capture.id]) + "\n");
  await take("finish");
  await signIn(page, randomUUID() + "@example.com");
  await button(page, "Account").waitFor();
  console.info("Signed in");
  await page.evaluate(async (id) => {
    const { claimGuest, guestOf } = await import("/src/scene/guest.ts");
    await claimGuest(guestOf(id));
  }, capture.place);
  channel.write(JSON.stringify(["build", capture.id]) + "\n");
  await take("build");
  console.info("Build queued");
  await button(page, "Account").click();
  const modal = page.getByRole("dialog");
  const back = () => button(modal, width <= 800 ? "← Account" : "Account").click();
  await button(modal, "Security").click();
  await modal.getByText("This device", { exact: true }).waitFor();
  console.info("Session verified");
  await back();
  await button(modal, "Plan").click();
  await modal.getByRole("heading", { name: "Usage" }).waitFor();
  console.info("Usage verified");
  await back();
  await button(modal, "Team").click();
  const colleague = randomUUID() + "@example.com";
  await modal.getByLabel("Email").fill(colleague);
  await button(modal, "Invite").click();
  const invite = await take(colleague);
  const second = await browser.newPage({ viewport });
  await local(second.context());
  await second.goto(origin + "/#invite=" + invite);
  await button(second, "Sign in").click();
  await signIn(second, colleague);
  const accepted = second.waitForResponse(
    (r) => r.url().endsWith("/api/v1/invites/accept") && r.ok(),
  );
  await button(second, "Accept").click();
  const team = (await (await accepted).json()).id;
  await button(second, "Account").waitFor();
  console.info("Invitation accepted");
  if (width <= 800) await button(modal, "← Account").click();
  await button(modal, "Share place").click();
  console.info("Share opened");
  const outsider = randomUUID() + "@example.com";
  await modal.getByLabel("Email").fill(outsider);
  console.info("Share recipient entered");
  await button(modal, "Share").click();
  await expect(modal.getByText("Shared", { exact: true })).toBeVisible();
  console.info("Place shared");
  await back();
  await button(modal, "Activity").click();
  const grant = modal.getByText(/granted access/);
  await grant.waitFor();
  if (!(await grant.textContent()).includes(outsider))
    throw Error("Share recipient not identified");
  console.info("Activity verified");
  await back();
  await button(page, "Delete account").click();
  const confirm = () => button(page.getByRole("alertdialog"), "Delete account").click();
  await confirm();
  await modal.getByRole("combobox").selectOption({ index: 1 });
  await button(page, "Continue").click();
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/v1/me") && r.request().method() === "DELETE" && r.status() === 202,
  );
  await confirm();
  await pending;
  const profile = second.waitForResponse((r) => r.url().endsWith("/api/v1/people/me") && r.ok());
  await second.reload();
  const org = (await (await profile).json()).organization;
  if (org.id !== team || org.role !== "owner") throw Error("Handover failed");
  await button(second, "Account").click();
  await expect(second.getByRole("button", { name: /Owner$/ })).toBeVisible();
  await second.close();
  await page.close();
}
async function local(context) {
  await context.route("**/*", (route) =>
    new URL(route.request().url()).origin === origin ? route.continue() : route.abort(),
  );
  context.on("response", (r) => {
    if (r.status() >= 400)
      console.info(
        r.request().method(),
        new URL(r.url()).pathname.split("/").slice(0, 4).join("/"),
        r.status(),
      );
  });
}
try {
  for (let i = 0; !existsSync(socketPath) && i < 300 && api.exitCode === null; i++)
    await delay(100);
  if (!existsSync(socketPath)) throw Error("API not ready");
  server.listen(port, "127.0.0.1");
  await once(server, "listening");
  for (const engine of [chromium, webkit]) {
    if (process.argv[2] && process.argv[2] !== "all" && engine.name() !== process.argv[2]) continue;
    const browser = await engine.launch();
    try {
      for (const width of [360, 1440]) {
        console.info(engine.name(), width);
        await visit(browser, width);
        console.info("PASS", engine.name(), width);
      }
    } finally {
      await browser.close();
    }
  }
} catch (error) {
  // Do not print Playwright call logs or make traces of a sign-in.
  console.error(
    error.name,
    String(error.message)
      .split(":")[0]
      .replace(/[^A-Za-z. ]/g, "")
      .slice(0, 36),
    error.stack?.split("\n").find((line) => line.includes("at visit")),
  );
  process.exitCode = 1;
} finally {
  server.close();
  await app.close();
  api.kill();
}
