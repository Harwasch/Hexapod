import { test, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { execFileSync } from "node:child_process";

const scripts = resolve(import.meta.dirname, "../../../tools/live/scripts");
test.use({ trace: "off" });
test("approve the matching bridge, then drag and save an uncertain camera", async ({
  page,
  request,
}) => {
  const token = randomUUID();
  const env = {
    ...process.env,
    LIVE_STATE: resolve(tmpdir(), "bridge-" + randomUUID()),
    API_WRITE_TOKEN: token,
  };
  const { api } = JSON.parse(
    execFileSync(resolve(scripts, "dev-up.sh"), ["--synthetic", "--no-workers"], {
      env,
      encoding: "utf8",
    }),
  ) as { api: string };
  const headers = { Authorization: "Bearer " + token };
  let path = "";
  try {
    const name = "Simulated studio " + randomUUID().slice(0, 6);
    const place = (await (
      await request.post(api + "/scenes", { headers, data: { name } })
    ).json()) as { id: string };
    path = api + "/scenes/" + place.id;
    const invite = (await (
      await request.post(api + "/tapo/device", { data: { computer: "Kitchen-PC" } })
    ).json()) as { poll: string; requestId: string; word: string };
    await page.addInitScript((writeToken) => {
      localStorage.setItem(
        "twin.settings.v1",
        JSON.stringify({ state: { writeToken }, version: 3 }),
      );
    }, token);
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      expect(url.href).not.toContain(invite.requestId);
      const response = await route.fetch({
        url: api + url.pathname.slice("/api/v1".length) + url.search,
      });
      await route.fulfill({ response });
    });
    await page.goto("/scene.html#bridge/" + invite.requestId);
    await expect(page.getByText(invite.word)).toBeVisible();
    if (await page.getByRole("button", { name, exact: true }).count())
      await page.getByRole("button", { name, exact: true }).click();
    await expect(page.getByText("Add this camera bridge to " + name + "?")).toBeVisible();
    await expect(page.getByText("Kitchen-PC")).toBeVisible();
    await expect(page.getByText(/Requested .* ago/)).toBeVisible();
    await page.getByRole("checkbox", { name: /The word matches.*Add bridge/ }).click();
    await expect(page.getByText("Approved")).toBeVisible();
    const result = await request.post(api + "/tapo/poll", {
      headers: { Authorization: "Bearer " + invite.poll },
    });
    expect(((await result.json()) as { state: string }).state).toBe("approved");
    const [first] = (await (await request.get(path + "/sensors", { headers })).json()) as {
      id: string;
      name: string;
    }[];
    if (!first) throw Error("Missing camera");
    const calibration = path + "/sensors/" + first.id + "/calibration";
    await request.put(calibration, {
      headers,
      data: {
        intrinsics: [420, 420, 319.5, 179.5],
        pose: [0, 0, 0, 0, 0, 0, 1],
        method: "T2/test",
        registration: "lost",
        reason: "Too little texture",
        quality: 0,
      },
    });
    await page.getByRole("link", { name }).click();
    const card = page.locator('[data-sensor="' + first.name + '"]');
    await card.locator(".camera-open").click();
    await expect(card.getByText(/Not sure/)).toBeVisible();
    if (await card.getAttribute("data-enlarged"))
      await card.getByRole("button", { name: "Sensor details" }).click();
    await card.getByText("Adjust camera").click();
    const canvas = page.locator("canvas[data-placing]");
    // Returning from the enlarged camera resizes the stage. Wait for the
    // transition and Three's next render before aiming at the centre handle.
    await canvas.evaluate(async (node) => {
      const stage = node.closest(".stage");
      if (!stage) throw Error("Missing stage");
      await Promise.all(stage.getAnimations().map((animation) => animation.finished));
      await new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      );
    });
    const box = await canvas.boundingBox();
    if (!box) throw Error("Missing editor");
    const x = box.x + box.width / 2,
      y = box.y + box.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + 55, y + 20, { steps: 8 });
    await page.mouse.up();
    await expect(card.getByText("Save pose")).toBeEnabled();
    await card.getByText("Rotate").click();
    await card.getByText("Save pose").click();
    await expect(card.getByText("Placed")).toBeVisible();
    await expect(canvas).toHaveCount(0);
    const history = (await (await request.get(calibration, { headers })).json()) as {
      method: string;
      pose: number[];
    }[];
    expect(history.at(-1)?.method).toBe("manual");
    expect(history.at(-1)?.pose.slice(0, 3)).not.toEqual([0, 0, 0]);
  } finally {
    try {
      await page.close();
      if (path) await request.delete(path, { headers });
    } finally {
      execFileSync(resolve(scripts, "dev-down.sh"), [], { env });
    }
  }
});
