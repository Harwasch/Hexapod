/**
 * Robot physics in a real browser: the MuJoCo WASM worker loads through Vite, runs the floor
 * cleaner through the synthetic scanned room faster than real time, and leaves the page's
 * own frame loop alone while it runs at real time.
 */
import { expect, test, type Page } from "@playwright/test";

const PAGE = `<!doctype html><html><body><script type="module">
const physics = await import("/src/scene/simulator/physics/index.ts");
const room = (await import("/src/scene/simulator/physics/fixtures/room.json")).default;
// Physics (x, y) is scene (x, 0, -y): from the near room, through the doorway, to the far one.
const job = { kind: "goto", from: { at: [-1.5, 0, 1.6] }, to: [1.8, 0, -1.6] };
window.__run = (speed, seconds) => new Promise((resolve, reject) => {
  const t0 = performance.now();
  let frames = 0, last = 0, ready;
  const tick = () => { frames++; if (!done) requestAnimationFrame(tick); };
  let done = false;
  requestAnimationFrame(tick);
  const run = physics.start({ scene: room, robot: "floor-cleaner", job }, { speed });
  run.subscribe((m) => {
    if (m.ready) { ready = m.ready; frames = 0; last = performance.now(); }
    if (m.frame && seconds && m.frame.t >= seconds) run.stop();
  });
  run.done.then((result) => {
    done = true;
    const wall = (performance.now() - last) / 1000;
    const sim = run.frames.at(-1)?.t ?? 0;
    resolve({ result, sim, wall, fps: frames / wall, loadSeconds: ready?.loadSeconds, total: (performance.now() - t0) / 1000 });
  }, reject);
});
window.__ready = true;
</script></body></html>`;

async function open(page: Page) {
  await page.route("**/__robot-physics", (route) =>
    route.fulfill({ contentType: "text/html", body: PAGE }),
  );
  await page.goto("/__robot-physics");
  await page.waitForFunction(() => (window as unknown as { __ready?: boolean }).__ready);
}

interface Out {
  result: { ok: boolean };
  sim: number;
  wall: number;
  fps: number;
  loadSeconds: number;
}

test("drives through the doorway faster than real time", async ({ page }) => {
  await open(page);
  const out = await page.evaluate(() =>
    (window as unknown as { __run: (s: number) => Promise<Out> }).__run(Infinity),
  );
  test.info().annotations.push({ type: "measure", description: JSON.stringify(out) });
  expect(out.result.ok).toBe(true);
  expect(out.sim / out.wall).toBeGreaterThan(1);
});

test("runs at real time without slowing the page's frames", async ({ page }) => {
  await open(page);
  const out = await page.evaluate(() =>
    (window as unknown as { __run: (s: number, t: number) => Promise<Out> }).__run(1, 6),
  );
  test.info().annotations.push({ type: "measure", description: JSON.stringify(out) });
  expect(out.sim / out.wall).toBeGreaterThan(0.9);
  expect(out.fps).toBeGreaterThan(55);
});
