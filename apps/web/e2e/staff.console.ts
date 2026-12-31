import { expect, test } from "@playwright/test";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

const org = "11111111-1111-4111-8111-111111111111";
const person = "22222222-2222-4222-8222-222222222222";
const invite = "33333333-3333-4333-8333-333333333333";
const place = "44444444-4444-4444-8444-444444444444";
const time = "2026-05-12T11:20:00Z";
const user = { id: person, name: "Morgan", email: "morgan@example.com", role: "admin" };
const customer = {
  id: org,
  name: "Orchard Studio",
  kind: "team",
  deletedAt: null,
  ownerRequired: true,
  plan: "Team",
  people: [user],
  places: [place],
  invites: [{ id: invite, email: "riley@example.com", role: "viewer" }],
  storageBytes: 5400000000,
  generatedBytes: 12000000000,
  dailyScans: 4,
  dailyBuilds: 2,
  builds: [{ id: place, recipe: "photo-mesh", status: "complete", costUsd: 0.14, createdAt: time }],
  adjustments: true,
  payments: [{ reference: invite, name: "Invoice", currency: "USD", decimals: 2, available: 1250 }],
};
const folder = process.env.PIECE && join(process.env.PIECE, "pictures");
const pictures: string[] = [];
test.afterAll(async () => {
  if (folder)
    await writeFile(
      join(folder, "index.html"),
      `<!doctype html><meta name="viewport" content="width=device-width"><title>Staff console</title><style>body{background:#141618;color:white;font:16px system-ui}img{max-width:100%}a{color:white}section{margin:24px}</style><h1>Staff console</h1>` +
        pictures
          .map(
            (name) =>
              `<section><a href="${name}.png">${name}</a><br><img loading="lazy" alt="${name}" src="${name}.png"></section>`,
          )
          .join(""),
    );
});

for (const width of [390, 1440]) {
  test(`staff console at ${width}`, async ({ page, context }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    if (folder) await mkdir(folder, { recursive: true });
    async function picture(state: string) {
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      );
      if (!folder) return;
      const name = String(width) + "-" + state;
      await page.screenshot({
        path: join(folder, name + ".png"),
        fullPage: !(await page.getByRole("dialog").isVisible()),
        animations: "disabled",
      });
      pictures.push(name);
    }
    await page.addInitScript(() =>
      localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ version: 3, state: { writeToken: "sample" } }),
      ),
    );
    const modules: string[] = [];
    page.on("request", (req) => {
      if (/cesium|AdminApp|TokenField/i.test(req.url())) modules.push(req.url());
    });
    let authFails = true;
    await page.route("**/auth/**", (route) =>
      route.fulfill({
        status: authFails ? 401 : 200,
        json: { twoFactorRedirect: true, session: { token: "test.session.proof" } },
      }),
    );
    const commands: string[] = [];
    let suspended = false;
    let deleted = false;
    let personal = false;
    let fail = false;
    let empty = false;
    let pause: Promise<void> | undefined;
    await page.route("**/api/v1/staff/*", async (route) => {
      const req = route.request();
      expect(req.headers().authorization).toBe("Bearer test.session.proof");
      const action = req.url().split("/").at(-1)!;
      commands.push(action);
      const body = req.postDataJSON() as Record<string, unknown>;
      expect(body.reason).toBeTruthy();
      if (action === "visit") expect(body.placeId).toBe(place);
      if (action === "role") expect(body.personId).toBe(person);
      if (action === "refund" || action === "credit") expect(body.amount).toBe(25);
      if (action === "suspend") suspended = true;
      if (action === "restore") suspended = false;
      if (pause) await pause;
      const rows: Record<string, unknown> = {
        session: {
          role: "admin",
          personId: "me",
          actions: [
            "session",
            "customer",
            "find",
            "reports",
            "requests",
            "resend",
            "visit",
            "assign",
            "retire",
            "suspend",
            "restore",
            "role",
            "directory",
            "credit",
            "refund",
          ],
        },
        find: empty ? [] : [customer],
        customer: {
          ...customer,
          ...(personal
            ? {
                kind: "personal",
                people: [{ ...user, role: "owner" }],
                ownerRequired: false,
                generatedBytes: null,
                adjustments: false,
              }
            : {}),
          suspendedAt: suspended ? time : null,
          deletedAt: deleted ? time : null,
        },
        visit: {
          scene: { name: "South orchard", visitCount: 3, createdAt: time, version: 12 },
          thumbnail: null,
        },
        reports: [
          {
            id: org,
            createdAt: time,
            place: "Orchard",
            email: user.email,
            reason: "Incorrect location",
          },
        ],
        requests: [
          {
            id: org,
            createdAt: time,
            name: "Morgan",
            email: user.email,
            notes: "Orchard survey",
            videoReceivedAt: time,
          },
        ],
        directory: [user],
      };
      await route.fulfill({
        status: fail ? 404 : 200,
        contentType: "application/json",
        body: JSON.stringify(rows[action] ?? null),
      });
    });
    await page.goto("/admin.html");
    const button = (name: string) => page.getByRole("button", { name, exact: true });
    const click = (name: string) => button(name).click();
    const label = (name: string) => page.getByLabel(name, { exact: true });
    const dialog = page.getByRole("dialog");
    async function confirm(name: string, shot?: string) {
      await click(name);
      await expect(dialog).toBeVisible();
      await expect(dialog.getByLabel("Reason")).toHaveValue("");
      if (shot) await picture(shot);
      if (name === "Grant credit" || name === "Refund") {
        await label("Payment").selectOption(invite);
        await label("Amount USD").fill("0.25");
      }
      if (name === "Add staff") await label("Person ID").fill(person);
      if (name === "Change role")
        await page.getByRole("combobox", { name: "Role" }).selectOption({ label: "Remove" });
      await page
        .getByRole("combobox", { name: "Reason" })
        .selectOption(name === "Delete account" ? "customer_request" : "recovery");
      await dialog.getByRole("button").last().click();
      await expect(dialog).toHaveCount(0);
    }
    await expect(label("Email")).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem("twin.settings.v1"))).not.toContain(
      "sample",
    );
    await picture("login");
    await label("Email").fill("staff@example.com");
    await label("Password").fill("example");
    await page.getByRole("combobox", { name: "Reason" }).selectOption("support");
    await click("Sign in");
    await expect(page.getByRole("alert")).toHaveText("Sign-in failed");
    await picture("sign-in-error");
    authFails = false;
    await click("Sign in");
    await expect(label("App code")).toBeVisible();
    await picture("challenge");
    await click("Use backup code");
    await picture("backup");
    await label("Backup code").fill("sample");
    await click("Verify");
    await expect(button("Find")).toBeVisible();
    await picture("home");
    await label("Find customer").fill("orchard");
    empty = true;
    await confirm("Find", "reason");
    await expect(page.getByText("No results")).toBeVisible();
    await picture("empty");
    empty = false;
    let release!: () => void;
    pause = new Promise<void>((resolve) => {
      release = resolve;
    });
    await confirm("Find");
    await expect(page.getByText("Loading…")).toBeVisible();
    await picture("loading");
    release();
    pause = undefined;
    await expect(button("View customer")).toBeVisible();
    await picture("results");
    async function open(shot?: string) {
      await confirm("View customer", shot);
      await expect(page.getByText("Counted storage")).toBeVisible();
    }
    await open("customer-reason");
    await expect(button("Delete account")).toHaveCount(0);
    await picture("customer");
    fail = true;
    await confirm("Open place", "visit");
    await expect(page.getByRole("alert")).toHaveText("Unavailable");
    await picture("error");
    fail = false;
    await confirm("Open place");
    await expect(page.getByText("South orchard")).toBeVisible();
    await picture("place");
    for (const action of [
      "Suspend",
      "Restore",
      "Resend",
      "Grant credit",
      "Refund",
      "Assign Owner",
      "Delete account",
    ]) {
      personal = action === "Delete account";
      await open();
      if (personal) {
        await expect(button("Refund")).toHaveCount(0);
        await picture("personal");
      }
      if (action === "Restore") await picture("suspended");
      await confirm(action, action.replaceAll(" ", "-"));
      await expect(page.getByText("Done")).toBeVisible();
      if (action === "Resend") await picture("done");
    }
    deleted = true;
    await open();
    await expect(button("Suspend")).toHaveCount(0);
    await picture("deletion");
    await confirm("Reports", "reports-reason");
    await expect(page.getByText("Incorrect location")).toBeVisible();
    await picture("reports");
    await confirm("Scan requests", "requests-reason");
    await expect(page.getByText("Orchard survey")).toBeVisible();
    await picture("requests");
    await confirm("Staff", "directory-reason");
    await expect(button("Change role")).toBeVisible();
    await picture("directory");
    await confirm("Add staff", "add");
    await expect(page.getByText("Done")).toBeVisible();
    await confirm("Staff");
    await confirm("Change role", "role");
    await expect(page.getByText("Done")).toBeVisible();
    await context.setOffline(true);
    await expect(page.getByRole("alert")).toHaveText("Offline");
    await picture("offline");
    await context.setOffline(false);
    expect(await page.evaluate(() => JSON.stringify([sessionStorage, localStorage]))).not.toContain(
      "test.session.proof",
    );
    await click("Sign out");
    await expect(label("Email")).toBeVisible();
    expect(modules).toEqual([]);
    expect(new Set(commands).size).toBe(15);
  });
}
