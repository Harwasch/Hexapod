import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import type { components } from "@twin/contracts";

type Run = components["schemas"]["AgentRunRead"];
type Choice = components["schemas"]["RouteOption"];
test.use({ trace: "off" });
const base = process.env.E2E_SIGN_IN_URL!;
const placeKey = "wo_pk_" + "x".repeat(43);
const scene = { id: randomUUID(), name: "Studio", createdAt: new Date().toISOString(), version: 1 };
const card = (page: Page) => page.getByRole("region", { name: "Model agent" });
const button = (page: Page, name: string | RegExp) =>
  card(page).getByRole("button", { name, exact: typeof name === "string" });

async function serve(page: Page, mode: "paid" | "free" | "off" = "paid") {
  const iat = Math.floor(Date.now() / 1000);
  const token =
    "e30." + Buffer.from(JSON.stringify({ iat, exp: iat + 900 })).toString("base64url") + ".sig";
  const state = {
    yes: new Set<string>(),
    starts: [] as unknown[],
    consents: [] as unknown[],
    run: undefined as Run | undefined,
    links: 0,
    versions: 0,
    allowance: 3,
    offline: false,
    consentVersion: 1,
    rejectConsent: false,
  };
  await page
    .context()
    .route("https://terminal.invalid/**", (route) =>
      route.fulfill({ contentType: "text/html", body: "<p>Terminal</p>" }),
    );
  await page.route("**/*", async (route) => {
    const request = route.request();
    const { origin, pathname } = new URL(request.url());
    if (origin !== base) return route.abort();
    if (pathname === "/neon-auth/get-session")
      return route.fulfill({
        headers: { "set-auth-jwt": token },
        json: {
          session: { id: "s", token: "opaque" },
          user: { id: "u", email: "sam@example.com" },
        },
      });
    if (!pathname.startsWith("/api/v1/")) return route.continue();
    const path = pathname.replace("/api/v1/scenes/" + scene.id, "");
    const method = request.method();
    const send = (json: unknown) => route.fulfill({ json });
    if (path === "/api/v1/me") return send({ founder: false, ageConfirmed: true, minAge: 18 });
    if (path === "/snapshot") return send({ scene, sensors: [], events: [], elements: [] });
    if (path === "") return send(scene);
    if (path === "/api/v1/scenes") return send([scene]);
    if (path.endsWith("/token")) return route.fulfill({ status: 503, json: {} });
    if (!path.startsWith("/agent")) return send([]);
    expect(await request.headerValue("authorization")).toBe("Bearer " + token);
    if (path === "/agent/options") {
      if (state.offline) return route.abort();
      const options = (["ours", "claude", "computer"] as const).map((route): Choice => {
        const paid = route === "ours" && mode === "free";
        const reason =
          mode === "off"
            ? "not_offered"
            : state.run && ["queued", "starting", "running"].includes(state.run.status)
              ? "run_live"
              : paid
                ? "plan_required"
                : route !== "ours" && !state.allowance
                  ? "allowance_used"
                  : null;
        return {
          route,
          reason,
          available: !reason,
          consented: state.yes.has(route),
          consentVersion: state.consentVersion,
          left: paid ? 0 : route === "ours" ? 2 : state.allowance,
        };
      });
      return send({ options });
    }
    if (path === "/agent") {
      const versions = Array.from({ length: state.versions }, (_, i) => ({
        version: i + 1,
        before: { psnr: 22 + i, lpips: 0.4, depthMm: 32 },
        score: { psnr: 23 + i, lpips: 0.35, depthMm: 25 },
      }));
      return send({ versions, agentEnabled: !!state.yes.size, steps: [], tasks: [] });
    }
    if (path === "/agent/enabled") {
      if (method === "PUT") {
        const body = request.postDataJSON() as components["schemas"]["AgentSwitch"];
        state.consents.push(body);
        if (state.rejectConsent)
          return route.fulfill({ status: 409, json: { code: "consent_required" } });
        if (!body.enabled) state.yes.clear();
        else if (body.route && body.textVersion === 1) state.yes.add(body.route);
      }
      return send({ enabled: !!state.yes.size });
    }
    if (path === "/agent/runs") {
      if (method === "GET") return send(state.run ? [state.run] : []);
      const body = request.postDataJSON() as components["schemas"]["AgentRunCreate"];
      state.starts.push(body);
      expect(state.yes.has(body.route)).toBe(true);
      state.run = {
        id: randomUUID(),
        route: body.route,
        status: body.route === "ours" ? "queued" : "running",
        reason: null,
        capMicrousd: 5000000,
        spentMicrousd: 0,
        firstVersion: null,
        lastVersion: null,
        createdAt: scene.createdAt,
        startedAt: null,
        endedAt: null,
        saved: false,
      };
      return send({ run: state.run, placeKey: body.route === "computer" ? placeKey : null });
    }
    if (state.run && path === "/agent/runs/" + state.run.id) {
      if (method === "DELETE")
        Object.assign(state.run, { status: "cancelled", reason: "cancelled" });
      return send(state.run);
    }
    if (state.run && path === "/agent/runs/" + state.run.id + "/terminal" && method === "POST") {
      state.links++;
      return send({ url: `https://terminal.invalid/${state.links}` });
    }
    return send([]);
  });
  await page.goto(base + "/scene.html#" + scene.id);
  await page
    .getByRole("navigation", { name: "View" })
    .getByRole("button", { name: "Simulate" })
    .click();
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Model and robot" }).click();
  await expect(card(page)).toBeVisible();
  return state;
}

async function reopen(page: Page) {
  await page.getByRole("button", { name: "Close panel" }).click();
  await page.getByRole("button", { name: "Return to place", exact: true }).click();
  await page.getByRole("button", { name: "Simulate", exact: true }).click();
  await page.getByRole("button", { name: "Place menu" }).click();
  await page.getByRole("button", { name: "Model and robot" }).click();
}

async function shot(page: Page, state: string) {
  await page.evaluate(() => document.fonts.ready);
  const panel = card(page);
  expect(await panel.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  if (process.env.AGENT_SHOTS) {
    const size = page.viewportSize()!.width;
    await page.screenshot({
      path: `${process.env.AGENT_SHOTS}/${size}-${state}.png`,
      animations: "disabled",
    });
  }
}

for (const width of [390, 1440]) {
  test.describe(`customer at ${width}`, () => {
    test.use({
      viewport: { width, height: width === 390 ? 844 : 900 },
      hasTouch: width === 390,
      permissions: ["clipboard-read", "clipboard-write"],
    });

    test("WorldOps records consent, shows spend and versions, and can stop a subsequent build", async ({
      page,
    }) => {
      const state = await serve(page);
      await expect(button(page, /WorldOps/)).toContainText("2 builds left");
      await expect(card(page).getByText("3 left this month")).toHaveCount(2);
      await shot(page, "choices");
      await button(page, /WorldOps/).press("Enter");
      await expect(card(page)).toContainText(
        "Photos go to Anthropic and OpenAI. Anthropic keeps them for 30 days, longer if flagged or required by law.",
      );
      await shot(page, "ours-consent");
      await button(page, "Agree and start").press("Enter");
      await expect(card(page)).toContainText("Queued");
      expect(state.consents).toEqual([
        { enabled: true, source: "web", route: "ours", textVersion: 1 },
      ]);
      await shot(page, "queued");
      state.run!.status = "starting";
      await expect(card(page)).toContainText("Starting");
      await shot(page, "starting");
      state.versions = 2;
      Object.assign(state.run!, {
        status: "running",
        spentMicrousd: 1250000,
        firstVersion: 1,
        lastVersion: 2,
      });
      await expect(card(page)).toContainText("$1.25 of $5.00");
      await expect(card(page).getByText("Running")).toBeVisible();
      await shot(page, "ours-running");
      await card(page).getByText("Versions · 2").click();
      const scores = card(page).getByRole("definition");
      await expect(scores).toHaveCount(6);
      await expect(scores.nth(0)).toHaveText("Before 23 → After 24");
      await expect(scores.nth(3)).toHaveText("Before 22 → After 23");
      await expect(scores.first()).toMatchAriaSnapshot(`- definition: Before 23 After 24`);
      await shot(page, "versions");
      await card(page).getByText("Versions · 2").click();
      Object.assign(state.run!, { status: "done", reason: "cap_reached", spentMicrousd: 5000000 });
      await expect(card(page)).toContainText("Build limit reached");
      await expect(button(page, /WorldOps/)).toBeEnabled();
      await shot(page, "done");
      await button(page, /WorldOps/).click();
      await button(page, "Stop").click();
      await expect(card(page)).toContainText("Stopped");
      await expect(button(page, /WorldOps/)).toBeEnabled();
      await shot(page, "cancelled");
      expect(state.starts).toEqual([{ route: "ours" }, { route: "ours" }]);
      expect(state.consents).toHaveLength(1);
      await button(page, "Model menu").click();
      await shot(page, "menu");
      await card(page).getByRole("switch").click();
      await expect.poll(() => state.yes.size).toBe(0);
    });

    test("My Claude opens fresh isolated tabs, pauses and continues explicitly", async ({
      page,
    }) => {
      const state = await serve(page, "free");
      await expect(button(page, /WorldOps/)).toBeDisabled();
      await expect(card(page)).toContainText("Paid plan");
      await shot(page, "paid-plan");
      await button(page, /My Claude/).click();
      await expect(card(page)).toContainText(
        "Photos go to your own account, under its privacy settings.",
      );
      await shot(page, "claude-consent");
      await button(page, "Agree and start").click();
      await expect(button(page, "Open terminal")).toBeVisible();
      await shot(page, "claude-running");
      expect(state.links).toBe(0);
      for (const number of [1, 2]) {
        const opened = page.waitForEvent("popup");
        await button(page, "Open terminal").click();
        const tab = await opened;
        await expect(tab).toHaveURL(`https://terminal.invalid/${number}`);
        expect(await tab.evaluate(() => window.opener === null)).toBe(true);
        await tab.close();
      }
      expect(state.links).toBe(2);
      Object.assign(state.run!, { status: "paused", reason: "plan_limit", saved: true });
      await expect(button(page, "Continue")).toBeEnabled();
      await expect(card(page)).toContainText("Plan limit reached");
      await shot(page, "paused");
      expect(state.starts).toHaveLength(1);
      await button(page, "Continue").click();
      await expect(button(page, "Open terminal")).toBeVisible();
      expect(state.starts).toEqual([{ route: "claude" }, { route: "claude" }]);
      expect(state.consents).toHaveLength(1);
      Object.assign(state.run!, { status: "failed", reason: "machine_lost" });
      await expect(card(page)).toContainText("Machine disconnected");
      await expect(button(page, /My Claude/)).toBeEnabled();
      await shot(page, "failed");
    });

    test("My computer offers the site wheel and both clients' MCP configs, with the key once", async ({
      page,
    }) => {
      const state = await serve(page);
      for (const client of ["claude", "codex"]) {
        await button(page, /My computer/).click();
        if (client === "claude") await shot(page, "clients");
        await button(page, client === "claude" ? "Claude Code" : "Codex").click();
        if (client === "claude") {
          await expect(card(page)).toContainText(
            "Photos go to your own account, under its privacy settings.",
          );
          await shot(page, "computer-consent");
          await button(page, "Agree and start").click();
        }
        await expect(card(page)).toContainText(placeKey);
        await shot(page, client + "-key");
        await button(page, "Copy One-time key").click();
        expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
          `export WORLDOPS_PLACE_KEY='${placeKey}'`,
        );
        await button(page, "Copy Commands").click();
        const commands = await page.evaluate(() => navigator.clipboard.readText());
        expect(commands).toContain(`${base}/kit/worldops-0.1.0-py3-none-any.whl`);
        expect(commands).toContain(`WORLDOPS_URL='${base}/api/v1/mcp'`);
        expect(commands).toContain("worldops pull\n" + client);
        await card(page).locator("pre").last().scrollIntoViewIfNeeded();
        await shot(page, client + "-kit");
        await button(page, "MCP").click();
        const config = card(page).locator("pre").last();
        await expect(config).toContainText(
          client === "claude"
            ? "Bearer ${WORLDOPS_PLACE_KEY}"
            : 'bearer_token_env_var = "WORLDOPS_PLACE_KEY"',
        );
        await expect(config).not.toContainText(placeKey);
        await button(page, /^Copy (?:[.]mcp|~)/).click();
        expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
          await config.textContent(),
        );
        await config.scrollIntoViewIfNeeded();
        await shot(page, client + "-mcp");
        await button(page, "Dismiss setup").click();
        await expect(card(page)).not.toContainText(placeKey);
        if (client === "claude") await shot(page, "computer-running");
        expect(
          await page.evaluate(() => JSON.stringify([localStorage, sessionStorage])),
        ).not.toContain(placeKey);
        await reopen(page);
        await expect(button(page, "Stop")).toBeVisible();
        await expect(card(page)).not.toContainText(placeKey);
        await button(page, "Stop").click();
        await expect(card(page)).toContainText("Stopped");
      }
      expect(state.consents).toEqual([
        { enabled: true, source: "web", route: "computer", textVersion: 1 },
      ]);
      expect(state.starts).toEqual([
        { route: "computer", client: "claude" },
        { route: "computer", client: "codex" },
      ]);
    });

    test("reopening shows the last outcome and current eligibility", async ({ page }) => {
      const state = await serve(page);
      state.rejectConsent = true;
      await button(page, /WorldOps/).click();
      await button(page, "Agree and start").click();
      await expect(card(page).getByRole("alert")).toHaveText("Consent required");
      await expect(button(page, /WorldOps/)).toBeEnabled();
      await shot(page, "consent-required");
      expect(state.starts).toHaveLength(0);
      state.rejectConsent = false;
      state.offline = true;
      await page.route(
        "**/agent/options",
        async (route) => {
          await expect(page.getByRole("status", { name: "Loading model" })).toBeVisible();
          if (process.env.AGENT_SHOTS)
            await page.screenshot({ path: `${process.env.AGENT_SHOTS}/${width}-loading.png` });
          await route.fallback();
        },
        { times: 1 },
      );
      await reopen(page);
      const retry = page.getByRole("button", { name: "Reconnect" });
      await expect(retry).toBeVisible();
      if (process.env.AGENT_SHOTS)
        await page.screenshot({ path: `${process.env.AGENT_SHOTS}/${width}-offline.png` });
      state.offline = false;
      state.consentVersion = 2;
      await retry.click();
      await expect(button(page, /WorldOps/)).toBeDisabled();
      await expect(card(page)).toContainText("Update required");
      await shot(page, "update-required");
      state.consentVersion = 1;
      state.allowance = 0;
      await reopen(page);
      await expect(button(page, /My Claude/)).toBeDisabled();
      await expect(button(page, /My computer/)).toBeDisabled();
      await shot(page, "allowance-used");
      await button(page, /WorldOps/).click();
      await button(page, "Agree and start").click();
      await expect(card(page)).toContainText("Queued");
      state.allowance = 3;
      for (const [code, label] of [
        ["daily_cap", "Daily limit reached"],
        ["idle", "Inactive"],
        ["max_age", "Time limit reached"],
        ["agent_disabled", "Agent off"],
        ["no_gain", "No improvement"],
        ["provider_error", "Provider unavailable"],
        ["refusal", "Model declined"],
      ] as const) {
        Object.assign(state.run!, { status: code === "no_gain" ? "done" : "failed", reason: code });
        await reopen(page);
        await expect(card(page)).toContainText(label);
        await shot(page, code.replaceAll("_", "-"));
      }
    });

    test("not offered keeps the original Simulator card", async ({ page }) => {
      await serve(page, "off");
      await expect(button(page, "Build")).toBeVisible();
      await expect(card(page).getByRole("textbox", { name: "Nudge" })).toBeVisible();
      await expect(card(page)).not.toContainText("WorldOps");
      await shot(page, "off");
    });
  });
}

test("the tablet strip and landscape rail fit the controls", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1024 });
  await serve(page);
  await shot(page, "choices");
  await button(page, /My computer/).click();
  await button(page, "Codex").click();
  await button(page, "Agree and start").click();
  await expect(card(page)).toContainText(placeKey);
  await shot(page, "setup");
  await page.setViewportSize({ width: 844, height: 390 });
  await shot(page, "setup");
  await button(page, "MCP").click();
  await button(page, "Copy ~/.codex/config.toml").scrollIntoViewIfNeeded();
  await shot(page, "mcp");
});
