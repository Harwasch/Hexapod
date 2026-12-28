import { expect, test } from "@playwright/test";
import { writeFileSync } from "node:fs";

/** `Steadiness` of src/dev/steadyHarness.ts. */
interface Steadiness {
  lost: number;
  worse: number;
  covered: number;
  log: unknown[];
}

// The live 3D may only get better while a scan runs: no surface goes away, nothing flashes.
test.use({ viewport: { width: 640, height: 400 }, deviceScaleFactor: 1, trace: "off" });

const html = `<!doctype html><html><body style="margin:0;background:#101418">
<div id="stage" style="width:640px;height:400px"></div>
<script type="module">
import R from "/@react-refresh"; R.injectIntoGlobalHook(window);
window.$RefreshReg$ = () => {}; window.$RefreshSig$ = () => (t) => t;
window.__vite_plugin_react_preamble_installed__ = true;
</script>
<script type="module">
  const { startSteadyHarness } = await import("/src/dev/steadyHarness.ts");
  startSteadyHarness(document.getElementById("stage")).then(
    (r) => (window.__steady = r),
    (e) => (window.__steady = { failed: String(e?.stack ?? e) }),
  );
</script></body></html>`;

test("while a scan runs, the 3D only gets better", async ({ page }, info) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/__steady", (r) => r.fulfill({ contentType: "text/html", body: html }));
  await page.goto("/__steady");
  await page.waitForFunction(() => "__steady" in window, undefined, { timeout: 150_000 });
  const r = await page.evaluate(
    () => (window as unknown as { __steady: Steadiness & { failed?: string } }).__steady,
  );
  expect(r.failed).toBeUndefined();
  const { log, ...summary } = r;
  console.info("STEADY", JSON.stringify(summary));
  writeFileSync(info.outputPath("steady.json"), JSON.stringify(log));
  if (process.env.STEADY_SHOT) await page.screenshot({ path: process.env.STEADY_SHOT });
  expect(errors).toEqual([]);
  // Added up over the scan, as shares of the room. Before: 0.22 and 0.25 lost, 0.07 to 0.13 worse.
  // Now: below 0.001 lost, 0.0003 to 0.013 worse.
  expect(r.lost).toBeLessThan(0.02);
  expect(r.worse).toBeLessThan(0.04);
  // Steady because it is full, not because it holds things back.
  expect(r.covered).toBeGreaterThan(0.42);
});
