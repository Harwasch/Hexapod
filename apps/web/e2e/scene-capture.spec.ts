import { expect, test, type Page } from "@playwright/test";

// Keep the real capture page, MediaRecorder and guide. No physical camera or remote room.
async function open(
  page: Page,
  mode: "ready" | "denied" | "unsupported" | "token" | "offline" | "permission" | "expired",
  phone = false,
) {
  const scene = {
    id: crypto.randomUUID(),
    name: "Studio",
    version: 0,
    createdAt: new Date().toISOString(),
  };
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/browser-camera/link"))
      return phone
        ? route.fulfill({
            json: {
              qrSvg: '<svg xmlns="http://www.w3.org/2000/svg"/>',
              code: "123456",
              expiresAt: new Date(Date.now() + 600000).toISOString(),
            },
          })
        : route.fulfill({ status: 403 });
    if (path.endsWith("/snapshot"))
      return route.fulfill({ json: { scene, sensors: [], elements: [], events: [] } });
    if (path.endsWith("/recordings")) return route.fulfill({ status: 503, json: {} });
    return route.fulfill({ json: [] });
  });
  await page.route(/\/capture\/session\.ts(\?|$)/, (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `
      export const FPS=10;
      export async function joinPlace(){
        const mode=${JSON.stringify(mode)};
        if(mode==="expired") throw Error("token");
        if(mode==="token" || mode==="offline"){
          const video=document.querySelector("video");
          if(!video.readyState)await new Promise(done=>video.addEventListener("playing",done,{once:true}));
          throw Error(mode);
        }
        return {guest:false,test:true,sensorId:"camera"};
      }
      export async function connect(){
        return {push(){},wantEstimates(){},setLevel(){},close(){},hide(){},walk:{placed:0},motion(){},orient(){}};
      }
    `,
    }),
  );
  // The place's owner, as the camera page finds them: without a key it asks who is signed in.
  if (mode !== "expired")
    await page.addInitScript(() =>
      localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ state: { writeToken: "owner" }, version: 3 }),
      ),
    );
  await page.addInitScript((mode) => {
    Object.defineProperty(navigator, "mediaDevices", {
      value:
        mode === "unsupported"
          ? undefined
          : {
              async getUserMedia() {
                if (mode === "permission")
                  return new Promise(() => {
                    /* The permission prompt stays open. */
                  });
                if (mode === "denied") throw new DOMException("", "NotAllowedError");
                const frame = document.createElement("canvas");
                frame.width = 640;
                frame.height = 480;
                const ctx = frame.getContext("2d")!;
                setInterval(() => ctx.fillRect(0, 0, 640, 480), 100);
                return frame.captureStream(10);
              },
            },
    });
  }, mode);
  await page.goto(
    "/camera.html#" + scene.id + (mode === "expired" ? "/" + crypto.randomUUID() : ""),
  );
}

test.use({ hasTouch: true, viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });

test("a blocked in-app camera offers the scan link at the bottom of the screen", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "userAgent", { value: "Android; wv) Chrome/140" });
    Object.defineProperty(navigator, "clipboard", { value: undefined });
  });
  await open(page, "denied");
  const copy = page.getByRole("button", { name: "Copy link" });
  await expect(copy).toBeVisible();
  await expect(page.locator(".cap-problem span")).toHaveText("Open in your browser");
  const position = (await copy.boundingBox())!;
  expect(position.y).toBeGreaterThan(700);
  await copy.tap();
  const link = page.getByLabel("Link", { exact: true });
  await expect(link).toHaveValue(/\/scan#[a-f0-9-]+$/);
  expect((await link.boundingBox())!.y).toBeGreaterThan(700);
});

test("the static not-found page keeps a single way home in reach", async ({ page }) => {
  await page.goto("/404.html");
  await expect(page.getByRole("heading")).toHaveText("Page not found");
  const home = page.getByRole("link");
  await expect(home).toHaveAttribute("href", "/");
  await expect(home).toHaveCSS("min-height", "52px");
  expect((await home.boundingBox())!.y).toBeGreaterThan(700);
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(home).toBeInViewport({ ratio: 1 });
  expect((await home.boundingBox())!.y).toBeLessThan(650);
});

test("Record, quality and Stop stay clear of the guide and policy links after rotating", async ({
  page,
}) => {
  const errors: Error[] = [];
  page.on("pageerror", (error) => errors.push(error));
  await open(page, "ready");
  const record = page.getByRole("button", { name: "Record", exact: true });
  await expect(record).toHaveText("Record");
  await expect(record).toBeEnabled();
  await expect(record).toHaveCSS("width", "88px");
  await expect(page.getByText("00:00")).toBeVisible();
  await expect(page.getByText("Test")).toBeVisible();
  for (const link of ["Privacy", "Terms"])
    await expect(page.getByRole("link", { name: link })).toHaveCSS("min-height", "44px");
  const quality = page.getByRole("button", { name: /Scan quality/ });
  await quality.tap();
  await expect(page.getByRole("list", { name: "What this device offers" })).toBeVisible();
  await quality.tap();
  await record.tap();
  const stop = page.getByRole("button", { name: "Stop" });
  await expect(stop).toHaveText("Stop");
  await expect(page.getByRole("status")).toHaveText("Scanning");
  await expect(page.locator(".cap-record span")).toHaveCSS("width", "58px");
  await stop.tap({ trial: true });
  await page.setViewportSize({ width: 844, height: 390 });
  await expect(stop).toBeInViewport({ ratio: 1 });
  await stop.tap();
  await expect(page.getByLabel("Camera", { exact: true })).toHaveCount(0);
  const retry = page.getByRole("button", { name: "Try upload again" });
  await expect(retry).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole("button", { name: "Open scan" })).toBeDisabled();
  const tried = page.waitForRequest("**/recordings");
  await retry.tap();
  await tried;
  expect(errors).toEqual([]);
});
test("camera access · waiting for permission leaves Close available", async ({ page }) => {
  await open(page, "permission");
  await expect(page.getByRole("status")).toHaveText("Allow camera");
  await expect(page.locator(".cap-record")).toHaveCount(0);
  await page.getByRole("link", { name: "Close" }).tap({ trial: true });
});

for (const [problem, title, action] of [
  ["expired", "Scan a new code", "Places"],
  ["denied", "Camera access needed", "Try again"],
  ["unsupported", "Camera unsupported", "Places"],
  ["offline", "Offline", "Try again"],
] as const) {
  test("camera access · " + problem, async ({ page }) => {
    await open(page, problem);
    await expect(page.getByText(title)).toBeVisible();
    await expect(page.locator(".cap-record")).toHaveCount(0);
    const primary = page.locator(".cap-problem").getByText(action, { exact: true });
    await expect(primary).toBeInViewport({ ratio: 1 });
    expect((await primary.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  });
}

test("camera access · someone the place does not open for can sign in here", async ({ page }) => {
  await open(page, "token");
  await expect(page.getByRole("heading", { name: "Sign in to scan" })).toBeVisible();
  await expect(page.locator(".cap-record")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Close" })).toHaveAttribute("href", /^scene\.html#/);
});

test("an unsupported camera can pass the scan to a phone when a code is available", async ({
  page,
}) => {
  await open(page, "unsupported", true);
  await expect(page.getByText("Camera unsupported")).toBeVisible();
  await expect(page.getByTestId("phone-qr")).toBeInViewport({ ratio: 1 });
  await expect(page.getByTestId("pair-code")).toHaveText("123456");
  await expect(page.getByText("Try again")).toHaveCount(0);
});
