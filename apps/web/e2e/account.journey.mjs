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
  BILLING: "test",
};
const deliver = makeSender(config);
const app = await vite({
  configFile: false,
  envDir: false,
  resolve: { alias: { "@": resolve("src") } },
  define: {
    "import.meta.env.VITE_ORGANIZATIONS": '"true"',
    "import.meta.env.VITE_AUTH_SELF_HOSTED": '"true"',
    "import.meta.env.VITE_DATA_EXPORT": '"true"',
    "import.meta.env.VITE_LEGAL_LIVE": '"true"',
    "import.meta.env.VITE_BILLING": '"test"',
    "import.meta.env.VITE_API_BASE_URL": '""',
  },
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { entries: ["scene.html"] },
});
let visitNumber = 0;
const server = createServer(async (req, res) => {
  const upload = /^\/storage\/([a-f0-9-]{36})$/.exec(req.url);
  if (upload && req.method === "PUT") {
    const bytes = [];
    for await (const chunk of req) bytes.push(chunk);
    if (Buffer.concat(bytes).toString() !== "0123456789") {
      res.writeHead(400);
    } else {
      channel.write(JSON.stringify(["part", upload[1]]) + "\n");
      res.writeHead(200, { ETag: await take("part") });
    }
    res.end();
  } else if (req.url.startsWith("/api/")) {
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
  await page.getByLabel("Accept Terms").check();
  await page.getByLabel("Accept Privacy").check();
  await button(page, "Accept").click();
}
async function visit(browser, width) {
  visitNumber++;
  const viewport = { width, height: 900 };
  const page = await browser.newPage({ viewport });
  await local(page.context());
  let permissions = 0;
  page.on("dialog", async (dialog) => {
    if (dialog.message() === "Allow recording?") {
      permissions++;
      await dialog.accept();
    } else await dialog.dismiss();
  });
  const started = page.waitForResponse((r) => r.url().endsWith("/api/v1/guest-scans"));
  await page.goto(origin + "/scan.html");
  const response = await started;
  if (!permissions || response.status() !== 201) throw Error("Visitor scan refused");
  console.info("Visitor consent verified");
  await page.waitForURL((url) => url.pathname === "/scene.html" && !!url.hash);
  const place = new URL(page.url()).hash.slice(1);
  // Only the storage transport is substituted. Browser registration, part
  // completion and the claim go through the application's production clients.
  const recording = page.waitForResponse((r) => r.url().endsWith("/recordings"));
  await page.evaluate(async (placeId) => {
    const { guestOf } = await import("/src/scene/guest.ts");
    const { joinPlace } = await import("/src/capture/session.ts");
    const { uploadRecording } = await import("/src/capture/upload.ts");
    const guest = guestOf(placeId);
    const seat = await joinPlace(guest);
    await uploadRecording({
      access: guest,
      sensorId: seat.sensorId,
      recording: new Blob(["0123456789"], { type: "video/mp4" }),
      startedAt: Date.now() - 12_000,
      duration: 12,
      seeds: [],
      width: 320,
      height: 240,
      onProgress: () => undefined,
    });
  }, place);
  console.info("Recording finished");
  const capture = { id: (await (await recording).json()).captureId, place };
  channel.write(JSON.stringify(["finish", capture.id]) + "\n");
  await take("finish");
  const owner = randomUUID() + "@example.com";
  const name = "Person" + randomUUID().replaceAll("-", "");
  await page.reload();
  await button(page, "Save and get the detailed scan").click();
  let claimed = false;
  page.on("response", (r) => {
    if (r.url().endsWith("/guest-scans/claim") && r.ok()) claimed = true;
  });
  await Promise.all([
    page.waitForEvent("framenavigated", {
      predicate: (frame) => claimed && frame === page.mainFrame(),
    }),
    signIn(page, owner),
  ]);
  console.info("Terms accepted");
  await page.goto(origin + "/scene.html");
  await button(page, "Account").waitFor();
  console.info("Signed in");
  await page.evaluate(async (name) => {
    const { client } = await import("/src/account/api.ts");
    const { customerToken } = await import("/src/scene/account.ts");
    await client(customerToken()).rename(name);
  }, name);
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
  if ((await take(outsider)) !== place) throw Error("Share delivery does not name this place");
  console.info("Place shared");
  await back();
  await button(modal, "Activity").click();
  const grant = modal.getByText(/granted access/);
  await grant.waitFor();
  if (!(await grant.textContent()).includes(outsider))
    throw Error("Share recipient not identified");
  console.info("Activity verified");
  await page.goto(origin + "/scene.html?account=privacy");
  await button(modal, "Request export").click();
  await button(modal, "Refresh").waitFor();
  channel.write(JSON.stringify(["export", null]) + "\n");
  await take("export");
  await button(modal, "Refresh").click();
  const zip = page.waitForEvent("download");
  await button(modal, "Download 1").click();
  const archive = await zip;
  const stream = await archive.createReadStream();
  let signature = "";
  for await (const block of stream) {
    if (signature.length < 2) signature += Buffer.from(block).subarray(0, 2).toString();
  }
  if (!signature.startsWith("PK") || (await archive.failure())) throw Error("Missing archive");
  await archive.delete();
  console.info("Export verified");
  await button(page, "Delete account").click();
  const confirm = () => button(page.getByRole("alertdialog"), "Delete account").click();
  await confirm();
  await modal
    .getByRole("combobox")
    .filter({ hasText: "Choose new Owner" })
    .selectOption({ index: 1 });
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
  channel.write(JSON.stringify(["erase", [owner, name]]) + "\n");
  await take("erase");
  console.info("Erasure verified");
  await second.close();
  await page.close();
}
async function local(context) {
  await context.routeWebSocket("**/*", (socket) => socket.close());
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
  for (const engine of [webkit, chromium]) {
    if (process.argv[2] && process.argv[2] !== "all" && engine.name() !== process.argv[2]) continue;
    const browser = await engine.launch(
      engine === chromium
        ? {
            args: [
              "--use-gl=angle",
              "--use-angle=swiftshader",
              "--enable-unsafe-swiftshader",
              "--ignore-gpu-blocklist",
            ],
          }
        : {},
    );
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
  if (api.exitCode === null && api.signalCode === null) {
    const stopped = once(api, "exit");
    api.kill();
    await stopped;
  }
}
