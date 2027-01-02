import { expect, test, type Page } from "@playwright/test";

/**
 * Every step of signing in, on a phone, by touch. Neon and the API are played by routes that
 * keep state, so a step the server didn't store shows up as one that never ends.
 */
const base = process.env.E2E_SIGN_IN_URL!;
const teams = process.env.VITE_ORGANIZATIONS === "true";
test.use({
  viewport: { width: 390, height: 844 },
  hasTouch: true,
  trace: "off",
});

const OFFICE = { id: "office", name: "Office", createdAt: "2026-12-20T12:00:00Z", version: 0 };
const EMAIL = "sam@example.com";
const CODE = "123456";
const PASSWORD = "correct horse";

interface World {
  session: boolean;
  age: boolean;
  founder: boolean;
  deleted: boolean;
  verified: boolean;
  /** Paths that fail, and how: an HTTP status, or 0 for no answer. */
  broken: Map<string, number>;
  calls: string[];
}

function jwt() {
  const iat = Math.floor(Date.now() / 1000);
  const claims = Buffer.from(JSON.stringify({ iat, exp: iat + 900 })).toString("base64url");
  return `e30.${claims}.sig`;
}

async function open(page: Page, start: Partial<World> = {}, key = ""): Promise<World> {
  const world: World = {
    session: false,
    age: false,
    founder: false,
    deleted: false,
    verified: true,
    broken: new Map(),
    calls: [],
    ...start,
  };
  if (key)
    await page.addInitScript((writeToken) => {
      const state = { state: { writeToken }, version: 3 };
      localStorage.setItem("twin.settings.v1", JSON.stringify(state));
    }, key);
  await page.route(/\/(neon-auth|api\/v1)\//, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/(neon-auth|api\/v1)/, "");
    world.calls.push(`${request.method()} ${path}`);
    const broken = world.broken.get(path);
    if (broken === 0) return route.abort();
    if (broken) return route.fulfill({ status: broken, json: {} });
    const refuse = (status: number, code: string) =>
      route.fulfill({ status, json: { code, message: code } });
    const body = (request.postDataJSON() ?? {}) as Record<string, string>;
    const signIn = () => {
      world.session = true;
      return route.fulfill({ json: { token: "opaque", user: { email: EMAIL } } });
    };
    switch (path) {
      case "/get-session":
        return world.session
          ? route.fulfill({
              headers: { "set-auth-jwt": jwt() },
              json: { session: { id: "s", token: "opaque" }, user: { id: "u", email: EMAIL } },
            })
          : route.fulfill({ json: null });
      case "/sign-in/email-otp":
        return body.otp === CODE ? signIn() : refuse(400, "INVALID_OTP");
      case "/sign-in/email":
        if (body.password !== PASSWORD) return refuse(401, "INVALID_EMAIL_OR_PASSWORD");
        return world.verified ? signIn() : refuse(403, "EMAIL_NOT_VERIFIED");
      case "/email-otp/verify-email":
        if (body.otp !== CODE) return refuse(400, "INVALID_OTP");
        world.verified = true;
        return route.fulfill({ json: { status: true } });
      case "/sign-out":
        world.session = false;
        return route.fulfill({ json: { success: true } });
      case "/me/age":
        world.age = true;
        break;
      case "/me/founder":
        world.founder = world.age = true;
        break;
      case "/people/me":
        return route.fulfill({
          json: {
            id: "member",
            email: EMAIL,
            name: "Sam",
            homeOrganizationId: "home",
            organization: { id: "home", kind: "personal", name: "Home", role: "owner" },
          },
        });
      case "/entitlements":
        return route.fulfill({ json: { activityLog: false, sso: false } });
      case "/me":
        if (request.method() !== "DELETE") break;
        world.deleted = true;
        return route.fulfill({
          status: 202,
          json: { purgeAfter: new Date(Date.now() + 7 * 86400000).toISOString() },
        });
      case "/scenes":
        return (await request.headerValue("authorization"))?.startsWith("Bearer e30.")
          ? route.fulfill({ json: world.founder ? [OFFICE] : [] })
          : route.fulfill({ status: 401, json: {} });
      default:
        return route.fulfill({ json: path.startsWith("/email-otp/") ? { success: true } : [] });
    }
    return route.fulfill({
      json: { ageConfirmed: world.age, minAge: 18, founder: world.founder, email: EMAIL },
    });
  });
  await page.goto(base + "/scene.html");
  return world;
}

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });

/** Every control is on screen and big enough for a thumb, and no field makes an iPhone zoom. */
async function fits(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready);
  const faults = await page.evaluate(() => {
    const out: string[] = [];
    if (document.documentElement.scrollWidth > innerWidth) out.push("page scrolls sideways");
    const area =
      ".sign-in, .account-menu, .account-sign-in, .scene-confirm, .tv-frame, .tv-actions";
    for (const root of document.querySelectorAll(area))
      for (const el of root.matches("button") ? [root] : root.querySelectorAll("button,input")) {
        const box = el.getBoundingClientRect();
        if (!box.width) continue;
        const label = el.textContent || el.getAttribute("aria-label");
        if (box.height < 44 || box.width < 44) out.push(`${label} is ${box.width}x${box.height}`);
        if (box.left < 0 || box.right > innerWidth) out.push(`${label} is off screen`);
        if (el.matches("input") && parseFloat(getComputedStyle(el).fontSize) < 16)
          out.push(`${label} zooms the page`);
      }
    return out;
  });
  expect(faults).toEqual([]);
  const dir = process.env.SIGN_IN_SHOTS;
  if (dir)
    await page.screenshot({ path: `${dir}/${test.info().project.name}-${name}.png`, scale: "css" });
}

async function byCode(page: Page) {
  await page.getByLabel("Email").fill(EMAIL);
  await button(page, "Email me a code").tap();
  await expect(page.getByText("Code sent to " + EMAIL)).toBeVisible();
  await page.getByLabel("Code", { exact: true }).fill(CODE);
  await button(page, "Sign in").tap();
}

const home = (page: Page) => expect(page.getByText("No places")).toBeVisible();

test("a new customer signs in by code, confirms their age, and stays signed in", async ({
  page,
}) => {
  const world = await open(page);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await fits(page, "sign-in");
  await page.getByLabel("Email").fill(EMAIL);
  await button(page, "Email me a code").tap();
  const code = page.getByLabel("Code", { exact: true });
  await code.fill("000000");
  await button(page, "Sign in").tap();
  await expect(page.getByRole("alert")).toHaveText("Wrong code");
  await fits(page, "code-wrong");
  await button(page, "Send again").tap();
  await expect(button(page, "Sent again")).toBeVisible();
  await code.fill(CODE);
  await button(page, "Sign in").tap();
  await expect(page.getByText(EMAIL)).toBeVisible();
  await fits(page, "age");
  await button(page, "I'm 18 or older").tap();
  await home(page);
  expect(world.age).toBe(true);
  await page.reload();
  await home(page);
  await button(page, "Account").tap();
  await expect(page.getByText(EMAIL)).toBeVisible();
});

test("the owner ties the sign-in to their existing places", async ({ page }) => {
  const world = await open(page, {}, "operator");
  await byCode(page);
  await expect(page.getByRole("heading", { name: "Your existing places" })).toBeVisible();
  await fits(page, "link");
  world.broken.set("/me/founder", 0);
  await button(page, "Use my existing places").tap();
  await expect(page.getByRole("alert")).toHaveText("Couldn't connect. Try again.");
  await fits(page, "link-failed");
  world.broken.set("/me/founder", 403);
  await button(page, "Use my existing places").tap();
  await expect(page.getByRole("alert")).toContainText("Start empty");
  world.broken.clear();
  await button(page, "Use my existing places").tap();
  await expect(page.getByText("Office")).toBeVisible();
  expect(world.founder).toBe(true);
  // The owner's account can't be deleted from here.
  await button(page, "Account").tap();
  await expect(button(page, "Sign out")).toBeVisible();
  await expect(button(page, "Delete account")).toHaveCount(0);
});

test("starting empty asks the age, and can still open the existing places", async ({ page }) => {
  const world = await open(page, {}, "operator");
  await byCode(page);
  await button(page, "Start empty").tap();
  world.broken.set("/me/age", 500);
  await button(page, "I'm 18 or older").tap();
  await expect(page.getByRole("alert")).toHaveText("That didn't work. Try again.");
  world.broken.clear();
  await button(page, "I'm 18 or older").tap();
  await home(page);
  expect(world.founder).toBe(false);
  await page.reload();
  await home(page);
  // Never a dead end: the empty list still leads to them.
  await fits(page, "empty");
  await button(page, "Use my existing places").tap();
  await expect(page.getByText("Office")).toBeVisible();
  expect(world.founder).toBe(true);
});

test("someone under age is told why, and signed out", async ({ page }) => {
  const world = await open(page);
  await byCode(page);
  await button(page, "I'm under 18").tap();
  await expect(page.getByRole("heading", { name: "You need to be 18 or older" })).toBeVisible();
  await fits(page, "under-age");
  expect(world.session).toBe(false);
  await button(page, "Back").tap();
  await expect(page.getByLabel("Email")).toBeVisible();
});

test("a password account is verified by code, and a wrong password says so", async ({ page }) => {
  await open(page, { verified: false, age: true });
  await button(page, "Use password").tap();
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill("not this one");
  await fits(page, "password");
  await button(page, "Sign in").tap();
  await expect(page.getByRole("alert")).toHaveText("Wrong email or password");
  await page.getByLabel("Password").fill(PASSWORD);
  await button(page, "Sign in").tap();
  await page.getByLabel("Code", { exact: true }).fill(CODE);
  await button(page, "Sign in").tap();
  await home(page);
});

test("signing out clears the open place list", async ({ page }) => {
  const world = await open(page, { session: true, age: true, founder: true });
  await expect(page.getByText("Office")).toBeVisible();
  await button(page, "Account").tap();
  await button(page, "Sign out").tap();
  await expect.poll(() => world.session).toBe(false);
  await expect(page.getByText("Office")).toHaveCount(0);
});

test("a new password account and a forgotten password both end signed in", async ({ page }) => {
  const world = await open(page, { age: true });
  await button(page, "Use password").tap();
  await button(page, "Create account").tap();
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("New password").fill(PASSWORD);
  await fits(page, "create-account");
  await button(page, "Create account").tap();
  await page.getByLabel("Code", { exact: true }).fill(CODE);
  await button(page, "Sign in").tap();
  await home(page);
  await button(page, "Account").tap();
  await button(page, "Sign out").tap();
  await expect.poll(() => world.session).toBe(false);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await button(page, "Use password").tap();
  await button(page, "Forgot password").tap();
  await page.getByLabel("Email").fill(EMAIL);
  await button(page, "Email me a code").tap();
  await page.getByLabel("Code", { exact: true }).fill(CODE);
  await page.getByLabel("New password").fill(PASSWORD);
  await fits(page, "new-password");
  await button(page, "Set password").tap();
  await home(page);
});

test("sign out and delete account work by touch, and say when they don't", async ({ page }) => {
  const world = await open(page, { session: true, age: true });
  await home(page);
  await button(page, "Account").tap();
  await fits(page, "account");
  world.broken.set("/sign-out", 0);
  await button(page, "Sign out").tap();
  await expect(page.getByRole("alert")).toHaveText(
    teams ? "Couldn’t complete" : "Couldn't connect. Try again.",
  );
  world.broken.clear();
  await button(page, "Delete account").tap();
  await expect(
    page.getByText(teams ? "Delete account?" : "Delete your account and every place?", {
      exact: true,
    }),
  ).toBeVisible();
  await fits(page, "delete");
  if (teams)
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete account" }).tap();
  else await button(page, "Delete").tap();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  expect(world.deleted).toBe(true);
  expect(world.session).toBe(false);
});

test("Google opens, and a failure to open it shows", async ({ page }) => {
  const world = await open(page);
  world.broken.set("/sign-in/social", 0);
  await button(page, "Continue with Google").tap();
  await expect(page.getByRole("alert")).toHaveText("Couldn't connect. Try again.");
  world.broken.clear();
  await page.route("**/neon-auth/sign-in/social", (route) => {
    const { disableRedirect } = route.request().postDataJSON() as { disableRedirect?: boolean };
    const url = base + "/scene.html?from=google";
    return route.fulfill({ json: { url, redirect: !disableRedirect } });
  });
  world.session = world.age = true;
  await button(page, "Continue with Google").tap();
  await page.waitForURL("**/scene.html?from=google");
  await home(page);
});
