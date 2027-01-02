import { expect, test } from "@playwright/test";

const PLACES =
  "factory warehouse depot construction store farm garden creek roadside cleanup recovery lumberyard substation living";

// Whatever a test does, nothing may break and nothing may be asked of another site. The built page here
// has no payment account behind it, so the reservation page sends a request and its pay buttons take nothing.
test.beforeEach(async ({ page, baseURL }) => {
  page.faults = [];
  page.on("pageerror", (e) => page.faults.push(e.message));
  page.on("console", (m) => m.type() === "error" && page.faults.push(m.text()));
  page.on("response", (r) => r.status() >= 400 && page.faults.push(`${r.status()} ${r.url()}`));
  page.on("request", (r) => {
    if (!/^(data|blob):/.test(r.url()) && !r.url().startsWith(baseURL)) page.faults.push(r.url());
    if (r.method() !== "GET") page.faults.push(`${r.method()} ${r.url()}`);
  });
});
test.afterEach(({ page }) => expect(page.faults).toEqual([]));

/** How many different colours a canvas shows: a blank one has one or two. */
const colours = (page, id) =>
  page.evaluate((id) => {
    const from = document.getElementById(id);
    const to = Object.assign(document.createElement("canvas"), { width: 64, height: 64 });
    const c = to.getContext("2d", { willReadFrequently: true });
    c.drawImage(from, 0, 0, 64, 64);
    const px = new Uint32Array(c.getImageData(0, 0, 64, 64).data.buffer);
    return new Set(px).size;
  }, id);
const drawn = (page, id) =>
  expect.poll(() => colours(page, id), { timeout: 60_000 }).toBeGreaterThan(200);

const sideways = (page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("draws every section and never scrolls sideways", async ({ page }) => {
  await page.goto("/");
  await drawn(page, "c-hero");
  for (const id of [
    "w-hand",
    "w-drone",
    "s-twin",
    "c-live",
    "c-sim",
    "c-time",
    "p-scan",
    "p-sim",
  ]) {
    await page.evaluate(
      (id) => document.getElementById(id).scrollIntoView({ block: "center" }),
      id,
    );
    await drawn(page, id);
  }
  expect(await sideways(page)).toBeLessThanOrEqual(0);
});

test("fills a phone's width with the place", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "wider screens keep space around it");
  await page.emulateMedia({ reducedMotion: "reduce" }); // as it stands, before anything turns it
  await page.goto("/");
  await drawn(page, "c-hero");
  const wide = await page.evaluate(() => {
    const from = document.getElementById("c-hero");
    const to = Object.assign(document.createElement("canvas"), { width: 200, height: 200 });
    const c = to.getContext("2d", { willReadFrequently: true });
    c.drawImage(from, 0, 0, 200, 200);
    const px = c.getImageData(0, 0, 200, 200).data;
    const columns = new Set();
    for (let i = 0; i < 40_000; i++) if (px[i * 4 + 3] > 128) columns.add(i % 200);
    return columns.size / 200;
  });
  expect(wide).toBeGreaterThan(0.88);
});

test("goes on from Scan to the twin and the simulation, by itself and on a tap", async ({
  page,
}, info) => {
  test.skip(info.project.name === "tablet", "the same as on the others");
  // A tall phone, where the section below is near enough to start loading too, and a slow first picture:
  // the first screen once took what that section had started as its own and never fetched the rest.
  if (info.project.name === "phone") await page.setViewportSize({ width: 393, height: 852 });
  // The show runs only as fast as a software renderer can draw it, which differs threefold by machine.
  test.setTimeout(360_000);
  await page.route("**/dec-*.webp", async (r) => {
    await new Promise((ok) => setTimeout(ok, 2500));
    await r.continue();
  });
  await page.goto("/");
  const [scan, live, sim] = await page.locator("#acts .ch").all();
  const on = (b, timeout) => expect(b).toHaveAttribute("aria-pressed", "true", { timeout });
  await drawn(page, "c-hero");
  await on(scan, 1000);
  await on(live, 300_000);
  await sim.click();
  await on(sim, 5000);
  await live.click();
  await on(live, 5000);
  await scan.click();
  await on(scan, 5000);
});

test("hints that the 3D can be turned, until someone has turned it", async ({ page }) => {
  await page.goto("/");
  const ghost = page.locator(".hero .ghost");
  const seen = () => ghost.evaluate((e) => +e.style.opacity);
  await expect.poll(seen, { timeout: 60_000 }).toBeGreaterThan(0.9);
  const box = await page.locator("#c-hero").boundingBox();
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  await page.mouse.move(x, y);
  await page.mouse.down();
  await expect.poll(seen).toBe(0);
  await page.mouse.move(x - 60, y, { steps: 4 });
  await page.mouse.up();
  // Nor at the pictures further down.
  await page.evaluate(() =>
    document.getElementById("c-live").scrollIntoView({ block: "center", behavior: "instant" }),
  );
  await drawn(page, "c-live");
  await page.waitForTimeout(6000);
  expect(
    await page.evaluate(() =>
      [...document.querySelectorAll(".ghost")].some((e) => +e.style.opacity),
    ),
  ).toBe(false);
});

test("keeps the scan button in the header, in line with the name", async ({ page }) => {
  await page.goto("/");
  const pill = page.locator("nav [data-scan]");
  const middle = async (l) => {
    const b = await l.boundingBox();
    return b.y + b.height / 2;
  };
  const name = page.locator("nav a").first();
  expect(Math.abs((await middle(pill)) - (await middle(name)))).toBeLessThan(3);
  await expect(page.locator(".hero [data-scan]")).toHaveCount(0);
  await page.evaluate(() =>
    document.getElementById("c-live").scrollIntoView({ behavior: "instant" }),
  );
  // Up to 860 px wide only the line of places stays, to leave the small screen to the 3D.
  if (page.viewportSize().width > 860) await expect(pill).toBeInViewport();
  else {
    await expect(page.locator("#reel")).toBeInViewport();
    await expect(pill).not.toBeInViewport();
  }
  expect((await pill.boundingBox()).width).toBeLessThan(200);
});

test("keeps the chosen place in the middle, with another on either side", async ({ page }) => {
  await page.goto("/");
  /** How far the chosen name is from the middle of the page's place line, and what is beside it. */
  const line = () =>
    page.evaluate(() => {
      const reel = document.getElementById("reel").getBoundingClientRect();
      const mid = reel.left + reel.width / 2;
      const names = [...document.querySelectorAll("#reel button")]
        .map((b) => ({ b, r: b.getBoundingClientRect() }))
        .sort((a, b) => a.r.left - b.r.left);
      const i = names.findIndex((n) => n.b.ariaPressed === "true");
      const { r } = names[i];
      return {
        off: Math.round(Math.abs((r.left + r.right) / 2 - mid)),
        page: Math.round(Math.abs(mid - document.documentElement.clientWidth / 2)),
        names: [i - 1, i, i + 1].map((k) => names[k]?.b.dataset.p),
        seen: names[i - 1]?.r.right > reel.left && names[i + 1]?.r.left < reel.right,
      };
    });
  const rests = (...names) =>
    expect.poll(line, { timeout: 30_000 }).toEqual({ off: 0, page: 0, names, seen: true });
  await rests("living", "factory", "warehouse");

  // A swipe to the right goes back past the first one, round to the last.
  const box = await page.locator("#reel").boundingBox();
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + box.width / 2, y);
  await page.mouse.down();
  for (let i = 1; i <= 8; i++) {
    await page.mouse.move(box.x + box.width / 2 + i * 11, y);
    await page.waitForTimeout(30);
  }
  await page.waitForTimeout(150);
  await page.mouse.up();
  await rests("cleanup", "living", "factory");
  await page.locator('#reel [data-p="factory"]').click();
  await rests("living", "factory", "warehouse");
});

test("runs a thread from every sensor to behind the place, clear of the others", async ({
  page,
}) => {
  await page.goto("/");
  await page.evaluate(() => document.fonts.ready);
  await expect(page.locator("#wires path:not(.pulse)")).toHaveCount(18);
  const wrong = await page.evaluate(() => {
    const o = document.getElementById("wires").getBoundingClientRect();
    const rel = (q) => ({
      l: q.left - o.left,
      r: q.right - o.left,
      t: q.top - o.top,
      b: q.bottom - o.top,
    });
    const text = (e) => {
      const g = document.createRange();
      g.selectNodeContents(e);
      return [...g.getClientRects()].map(rel);
    };
    const twin = rel(document.getElementById("s-twin").getBoundingClientRect());
    const mid = [(twin.l + twin.r) / 2, (twin.t + twin.b) / 2];
    const items = [...document.querySelectorAll("#net li:not(.node)")];
    const names = [...items.map((li) => li.children[1]), document.querySelector(".node b")];
    const lines = [...document.querySelectorAll("#wires path:not(.pulse)")].map((p) => {
      const n = p.getTotalLength();
      return Array.from({ length: 121 }, (_, i) => p.getPointAtLength((n * i) / 120));
    });
    const out = [];
    const hits = (P, q) => P.some((z) => z.x > q.l && z.x < q.r && z.y > q.t && z.y < q.b);
    // Where the place always covers them, they may meet.
    const covered = (z) =>
      Math.hypot(z.x - mid[0], z.y - mid[1]) < Math.min(twin.r - twin.l, twin.b - twin.t) * 0.3;
    lines.forEach((P, i) => {
      if (!covered(P[120])) out.push(`${i} stops short`);
      names.forEach(
        (e, k) => text(e).some((q) => hits(P, q)) && out.push(`${i} through name ${k}`),
      );
      items.forEach((li, k) => {
        const q = rel(li.firstElementChild.getBoundingClientRect());
        if (k !== i && hits(P, q)) out.push(`${i} through sensor ${k}`);
      });
      const free = P.filter((z) => !covered(z));
      lines.slice(i + 1).forEach((Q, k) => {
        const near = Q.filter((z) => !covered(z));
        const gap = Math.min(
          ...free.flatMap((a) => near.map((b) => Math.hypot(a.x - b.x, a.y - b.y))),
        );
        if (gap < 3) out.push(`${i} meets ${i + 1 + k}: ${gap.toFixed(1)}`);
      });
    });
    return out;
  });
  expect(wrong).toEqual([]);
});

test("opens every place", async ({ page }, info) => {
  test.skip(info.project.name === "tablet", "the same files as on desktop");
  await page.goto("/");
  await drawn(page, "c-hero");
  const picks = page.locator("#reel button");
  expect((await picks.evaluateAll((b) => b.map((x) => x.dataset.p))).sort()).toEqual(
    PLACES.split(" ").sort(),
  );
  for (const p of PLACES.split(" ").slice(1)) {
    await page.evaluate((p) => document.querySelector(`[data-p=${p}]`).click(), p);
    await expect(page.locator(`[data-p=${p}]`)).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(`[data-p=${p}]`)).toHaveAttribute("aria-busy", "false", {
      timeout: 60_000,
    });
    await drawn(page, "c-hero");
  }
});

test("the scan button opens the real scanner in this tab, on every device", async ({ page }) => {
  const scanner = "https://twin-web-f57.pages.dev/scan";
  await page.route(scanner, (r) =>
    r.fulfill({ contentType: "text/html", body: "<h1>Scanner</h1>" }),
  );
  await page.goto("/");
  await page.locator("nav [data-scan]").click();
  // Changing one's mind on the way leaves the page as it was, still moving.
  await page.evaluate(() => {
    document.getElementById("by-phone").click();
    document.getElementById("shut").click();
  });
  await expect(page.locator("#pick")).toBeHidden();
  const bar = () => page.locator("#acts i").first().getAttribute("style");
  await drawn(page, "c-hero");
  const was = await bar();
  await expect.poll(bar, { timeout: 30_000 }).not.toBe(was);
  await expect(page).not.toHaveURL(scanner);
  await page.locator("nav [data-scan]").click();
  await page.locator("#by-phone").click();
  await expect(page).toHaveURL(scanner, { timeout: 30_000 });
  // Back again, the choice is closed and works a second time.
  await page.goBack();
  await expect(page.locator("#pick")).toBeHidden();
  await page.locator("nav [data-scan]").click();
  await expect(page.locator("#by-drone")).toBeVisible();
  await page.locator("#shut").click();
  // An address this page's own QR code used to carry.
  await page.goto("/help");
  await page.goto("/#scan");
  await expect(page).toHaveURL(scanner, { timeout: 30_000 });
  page.faults = page.faults.filter((f) => f !== scanner);
});

// Answers every question on the reservation page. `asked` collects what reaches our API.
const house = (housenumber, street, city, state_code, postcode) => ({
  ...{ result_type: "building", country_code: "us" },
  ...{ housenumber, street, city, state_code, postcode },
});
const FOUND = [
  house("1", "Main Street", "Springfield", "IL", "62701"),
  house("1", "Main Street", "Springfield", "OR", "97478"),
];
const TOKEN = "q3VtN8sYw1Zr5KdLx7Bm2AqW9eRt4uYp";
const listen = async (page, status = 202) => {
  const asked = [];
  await page.route("**/v1/scan-requests", (r) => {
    asked.push(r.request().postDataJSON());
    return r.fulfill({ status, json: { status: "received", video: TOKEN } });
  });
  await page.route("**/scan-requests/video/status", (r) =>
    r.fulfill({ json: { received: false } }),
  );
  await page.route("https://api.geoapify.com/**", (r) => r.fulfill({ json: { results: FOUND } }));
  return asked;
};
const fill = async (page) => {
  await page.getByLabel("Inside").check();
  await page.getByLabel("Warehouse").check();
  await page.getByLabel("Over 10,000 sq ft").check();
  await page.getByLabel("Address").fill("1 Main St, Springfield");
  await page.getByLabel("Name").fill("Ada");
  await page.getByLabel("Email").fill("a@example.com");
};
const ANSWERS = {
  name: "Ada",
  email: "a@example.com",
  notes: "Drone scan\nInside: Warehouse, Over 10,000 sq ft",
  address: "1 Main St, Springfield",
  website: "",
};

test("asks what to scan, and claims no payment while none can be taken", async ({ page }) => {
  const asked = await listen(page);
  await page.goto("/#drone-scan");
  await drawn(page, "k-ship");
  await expect(page.locator("#cost")).toHaveText("$100");
  await expect(page.locator("#order")).not.toContainText(/test mode/i);
  await expect(page.locator("#q-size label").first()).toHaveText("Under 1 acre");
  await page.locator("#send").click();
  expect(asked).toEqual([]);
  await fill(page);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
  await page.locator("#send").click();
  await expect(page.locator("#wallets button:visible")).toHaveCount(1);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
  await page.locator("#by-card").click();
  await expect(page.locator("#card")).toBeHidden();
  await expect(page.locator("#paid")).toBeVisible();
  await expect(page.locator("#done")).toHaveText("Request sent");
  await expect(page.locator("#unpaid")).toContainText("Nothing was charged");
  expect(asked).toEqual([ANSWERS]);
  expected(page);
});

test("a request that fails says so and keeps the answers", async ({ page }) => {
  await page.goto("/#drone-scan");
  await fill(page);
  for (const [status, words] of [
    [502, "Please try again"],
    [429, "Please wait a minute"],
    [422, "check your email"],
  ]) {
    await listen(page, status);
    await page.locator("#send").click();
    await expect(page.locator("#trouble")).toContainText(words);
    await expect(page.locator("#paid")).toBeHidden();
    await expect(page.getByLabel("Email")).toHaveValue("a@example.com");
  }
  page.faults = page.faults.filter((f) => !/request|geoapify|502|429|422/.test(f));
});

test("a test key never tells the public they have paid", async ({ page }) => {
  await connect(page, "pk_test_x");
  await listen(page);
  await page.goto("/#drone-scan");
  await fill(page);
  await page.locator("#send").click();
  await page.locator("#wallets button:visible").click();
  await expect(page.locator("#unpaid")).toBeVisible();
  await expect(page.locator("#done")).toHaveText("Request sent");
  expected(page);
});

// Stands in for Stripe's script: it records what the page asks and presses its own wallet button.
const STRIPE = `window.Stripe = (key) => {
  const log = (window.asked = { key, confirmed: [] });
  return {
    elements: (o) => ({
      o,
      submit: async () => ({}),
      create: (kind) => {
        const on = {};
        return {
          on: (name, f) => (on[name] = f),
          mount: (at) => {
            const b = Object.assign(document.createElement("button"), {
              type: "button",
              textContent: kind,
              onclick: () => on.confirm?.({ billingDetails: { email: "wallet@example.com" } }),
            });
            document.querySelector(at).replaceChildren(b);
          },
        };
      },
    }),
    confirmPayment: async (p) => {
      log.confirmed.push([p.elements.o.amount, p.clientSecret, p.confirmParams.receipt_email]);
      return window.decline ? { error: { message: "Your card was declined." } } : {};
    },
  };
};`;
const connect = async (page, key) => {
  const sent = [];
  await page.route("https://js.stripe.com/**", (r) =>
    r.fulfill({ contentType: "text/javascript", body: STRIPE }),
  );
  await page.route("**/deposit", (r) => {
    if (r.request().method() === "GET") return r.fulfill({ json: { key } });
    sent.push(r.request().postDataJSON());
    return r.fulfill({ json: { secret: "cs_1" } }); // one payment for one request
  });
  return sent;
};
// These do send a request, and two reach for Stripe and the deposit; nothing else may go wrong.
const expected = (page) => {
  page.faults = page.faults.filter(
    (f) => !/js\.stripe\.com|api\.geoapify\.com|\/scan-requests|\/deposit$/.test(f),
  );
};

test("takes the deposit by Apple Pay or Google Pay", async ({ page }) => {
  const sent = await connect(page, "pk_live_x");
  const asked = await listen(page);
  await page.goto("/#drone-scan");
  await fill(page);
  await page.locator("#send").click();
  await page.getByRole("button", { name: "expressCheckout" }).click();
  await expect(page.locator("#paid")).toBeVisible();
  await expect(page.locator("#done")).toHaveText("Your spot is reserved");
  await expect(page.locator("#unpaid")).toBeHidden();
  expect(asked).toEqual([ANSWERS]);
  expect(sent).toEqual([{ token: TOKEN }]);
  expect(await page.evaluate(() => window.asked)).toEqual({
    key: "pk_live_x",
    confirmed: [[10000, "cs_1", "wallet@example.com"]],
  });
  expected(page);
});

test("a declined card says so, and trying again reuses the same payment", async ({ page }) => {
  const sent = await connect(page, "pk_test_x");
  const asked = await listen(page);
  await page.goto("/?test#drone-scan");
  await fill(page);
  await page.locator("#send").click();
  await page.locator("#edit").click();
  await page.locator("#send").click();
  await page.evaluate(() => (window.decline = true));
  await page.locator("#by-card").click();
  await page.locator("#next").click();
  await expect(page.locator("#trouble")).toHaveText("Your card was declined.");
  await page.evaluate(() => (window.decline = false));
  await page.locator("#next").click();
  await expect(page.locator("#paid")).toBeVisible();
  expect(sent).toEqual([{ token: TOKEN }, { token: TOKEN }]);
  expect(asked).toHaveLength(1); // going back and on again doesn't ask twice
  expect(await page.evaluate(() => window.asked.confirmed.length)).toBe(2);
  expected(page);
});

for (const id of ["help-scan", "help-fix", "help-delete"])
  test(`opens ${id}`, async ({ page }) => {
    await page.goto(`/#${id}`);
    await expect(page.locator(`#${id} h1, #${id} h2`).first()).toBeVisible();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });

test("shows every section whole on one screen, under the header", async ({ page }, info) => {
  const sizes = {
    desktop: [
      [1450, 775],
      [1280, 640],
    ],
    tablet: [
      [820, 1100],
      [1180, 740],
    ],
    phone: [
      [393, 659],
      [360, 600],
    ],
  }[info.project.name];
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height });
    const n = await page.locator("#home section").count();
    expect(n).toBe(7);
    for (let i = 0; i < n - 1; i++) {
      const seen = await page.evaluate((i) => {
        const s = document.querySelectorAll("#home section")[i];
        s.scrollIntoView({ behavior: "instant" });
        const all = [...s.querySelectorAll("h2, h3, p, li, button, input, .stage, .pic")]
          .map((e) => e.getBoundingClientRect())
          .filter((r) => r.width && r.height);
        return {
          top: Math.min(...all.map((r) => r.top)),
          under: document.querySelector("header").getBoundingClientRect().bottom,
          end: Math.max(...all.map((r) => r.bottom)),
          pic: Math.min(
            ...[...s.querySelectorAll(".stage, .pic, #s-twin")].map((e) => e.clientHeight),
          ),
        };
      }, i);
      const where = `section ${i + 1} at ${width} x ${height}`;
      expect(seen.top, where).toBeGreaterThanOrEqual(seen.under);
      expect(seen.end, where).toBeLessThanOrEqual(height);
      expect(seen.pic, where).toBeGreaterThan(110);
    }
  }
});

test("says in one sentence what it is", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".hero h1")).toHaveText("Teloverse is your living digital twin");
  await expect(page).toHaveTitle("Teloverse");
  await expect(page.locator(".hero em svg")).toBeVisible();
});

test("the first scan is a drone's and a person's together, with nothing to choose", async ({
  page,
}) => {
  await page.goto("/");
  await drawn(page, "c-hero");
  await expect(page.locator(".hero button")).toHaveText(["Scan", "4D digital twin", "Simulate"]);
  // Two at work, one coverage: the place is in full colour only once both are done.
  const both = await page.evaluate(() => {
    const { Pair } = window.Place.Drone;
    const calls = [];
    const pair = Object.create(Pair.prototype);
    pair.all = [
      { part: 1, over: 3, step: () => calls.push("drone") },
      { part: 0.4, over: 0, step: () => calls.push("hand") },
    ];
    pair.step(0.1);
    return { calls, part: pair.part, over: pair.over };
  });
  expect(both).toEqual({ calls: ["drone", "hand"], part: 0.4, over: 0 });
});

test("a shared link has its picture, and an unknown address its own page", async ({ page }) => {
  await page.goto("/");
  const picture = await page.locator('meta[property="og:image"]').getAttribute("content");
  const got = await page.request.get(new URL(picture).pathname);
  expect(got.headers()["content-type"]).toBe("image/jpeg");
  const said = (side) => page.locator(`meta[property="og:image:${side}"]`).getAttribute("content");
  const size = [await said("width"), await said("height")];
  await page.goto(new URL(picture).pathname);
  expect(
    await page.locator("img").evaluate((i) => [`${i.naturalWidth}`, `${i.naturalHeight}`]),
  ).toEqual(size);
  await page.goto("/404");
  await expect(page.locator("h1")).toHaveText("Page not found");
  await page.getByRole("link", { name: "Home" }).click();
  await expect(page.locator("#c-hero")).toBeVisible();
  expect(await (await page.request.get("/robots.txt")).text()).toContain("Allow: /");
});

test("the smallest phone never scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto("/");
  await drawn(page, "c-hero");
  for (const word of await page.locator(".vs h3").all())
    expect(await word.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
  const right = (at) => page.locator(at).evaluate((e) => e.getBoundingClientRect());
  expect((await right("nav [data-scan]")).left - (await right(".logo")).right).toBeGreaterThan(4);
});

test("offers US addresses while typing, by touch and by keyboard", async ({ page }) => {
  await listen(page);
  await page.goto("/#drone-scan");
  const field = page.getByLabel("US address");
  const list = page.locator("#found");
  await field.pressSequentially("1 Main St, Spr");
  await expect(list.getByRole("option")).toHaveText([
    "1 Main Street, Springfield, IL 62701",
    "1 Main Street, Springfield, OR 97478",
  ]);
  await expect(list).toBeInViewport({ ratio: 1 });
  // On a phone it also has to end above the keyboard, which takes about half the height.
  if (await page.evaluate(() => matchMedia("(pointer: coarse) and (max-width: 500px)").matches))
    await expect
      .poll(() => list.evaluate((e) => e.getBoundingClientRect().bottom / innerHeight))
      .toBeLessThan(0.52);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
  await field.press("ArrowDown");
  await field.press("Enter"); // takes the address, and does not send the form
  await expect(field).toHaveValue("1 Main Street, Springfield, IL 62701");
  await expect(list).toBeHidden();
  await expect(page.locator("#trouble")).toBeEmpty();
  await field.fill("1 Main Street");
  await list.getByRole("option").nth(1).click();
  await expect(field).toHaveValue("1 Main Street, Springfield, OR 97478");
  await field.press("End");
  await field.pressSequentially(" ");
  await expect(list).toBeVisible();
  await field.press("Escape");
  await expect(list).toBeHidden();
  expected(page);
});

test("says so when an address is not in the United States", async ({ page }) => {
  await listen(page);
  await page.route("**/v1/scan-requests", (r) =>
    r.fulfill({ status: 422, json: { title: "Invalid input", status: 422, code: "address" } }),
  );
  await page.goto("/#drone-scan");
  await fill(page);
  await page.getByLabel("US address").fill("10 Downing Street, London");
  await page.getByLabel("US address").press("Tab"); // not in the list, and taken all the same
  await page.locator("#send").click();
  await expect(page.locator("#trouble")).toHaveText(
    "Please enter a full US address, with city and state.",
  );
  await expect(page.getByLabel("US address")).toBeFocused();
  await expect(page.locator("#paid")).toBeHidden();
  page.faults = page.faults.filter((f) => !/422/.test(f));
  expected(page);
});
