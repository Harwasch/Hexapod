import { render, renderHook, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { useScanProgress } from "./useScanProgress";
import { ScanStatus } from "./ScanStatus";
import { dollars, fractionOf, label, type ScanProgress } from "./progress";

const base = { online: true, history: false, recording: false, arriving: false, empty: false };
const at = (step: ScanProgress["step"], extra: Partial<ScanProgress> = {}): ScanProgress => ({
  step,
  fraction: null,
  failedStep: null,
  error: null,
  updatedAt: new Date().toISOString(),
  improve: null,
  ...extra,
});

test("recording: leave Live to the strip, show Waiting for phone when data stops", () => {
  const { rerender, container } = render(
    <ScanStatus {...base} recording arriving progress={null} />,
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(container.querySelector("i.live-dot")).toBeNull();
  rerender(<ScanStatus {...base} recording progress={null} />);
  expect(screen.getByRole("status")).toHaveTextContent("Waiting for phone");
  expect(container.querySelector("i.live-dot")).toBeNull();
  rerender(<ScanStatus {...base} empty progress={null} />);
  expect(screen.getByRole("status")).toHaveTextContent("Waiting for phone");
  rerender(<ScanStatus {...base} progress={null} />);
  expect(screen.queryByRole("status")).toBeNull();
});

test("one word follows each real step, including builds without stage data", () => {
  const { rerender } = render(
    <ScanStatus {...base} progress={at("uploading", { fraction: 0.42 })} />,
  );
  for (const [step, word, detail] of [
    ["uploading", "Uploading", "Uploading 50%"],
    ["aligning", "Aligning", "Aligning photos 50%"],
    ["meshing", "Building", "Final model 50%"],
    ["texturing", "Building", "Final model 50%"],
    ["ready", "Ready", "Ready"],
  ] as const) {
    rerender(<ScanStatus {...base} progress={at(step, { fraction: 0.5 })} />);
    const status = screen.getByRole("status");
    expect(status.textContent).toBe(word);
    if (step !== "ready") expect(status).toHaveAccessibleName(detail);
  }
});
test("never leads confirmed bytes or the current stage", () => {
  expect(fractionOf(at("uploading", { fraction: 0.98, confirmedBytes: 20, totalBytes: 100 }))).toBe(
    0.2,
  );
  expect(
    fractionOf(at("uploading", { fraction: null, confirmedBytes: 20, totalBytes: 100 })),
  ).toBeNull();
  expect(label(at("meshing", { stage: "first", stageFraction: 0.999, fraction: 0.9 }))).toBe(
    "First model 99%",
  );
  expect(label(at("meshing", { stage: "final", stageFraction: null, fraction: 0.9 }))).toBe(
    "Final model",
  );
});

test("Preparing stands in the first slot; failures are words; history and offline hide it", () => {
  const { rerender } = render(<ScanStatus {...base} progress={at("preparing")} />);
  expect(screen.getByRole("status", { name: "Preparing" })).toBeVisible();
  rerender(
    <ScanStatus
      {...base}
      progress={at("failed", { failedStep: "uploading", error: "Network lost" })}
    />,
  );
  expect(screen.getByRole("status")).toHaveTextContent("Upload failed");
  expect(screen.getByRole("status")).toHaveAttribute("title", "Network lost");
  rerender(<ScanStatus {...base} history progress={at("uploading")} />);
  expect(screen.queryByRole("status")).toBeNull();
  rerender(<ScanStatus {...base} online={false} progress={at("uploading")} />);
  expect(screen.queryByRole("status")).toBeNull();
});

test("an old Ready stays quiet; a Make it better job takes over the bar", () => {
  const old = new Date(Date.now() - 3600000).toISOString();
  const { rerender } = render(<ScanStatus {...base} progress={at("ready", { updatedAt: old })} />);
  expect(screen.queryByRole("status")).toBeNull();
  rerender(<ScanStatus {...base} progress={at("ready", { improve: at("texturing") })} />);
  expect(screen.getByRole("status", { name: "Final model" })).toBeVisible();
});

test("a stored upload with no build yet is Uploaded, with a check and nothing turning", () => {
  const { container } = render(
    <ScanStatus {...base} progress={at("uploading", { fraction: 1 })} />,
  );
  expect(screen.getByRole("status", { name: "Uploaded" })).toBeVisible();
  expect(container.querySelector(".spin, .scan-meter")).toBeNull();
});

test("labels and prices", () => {
  expect(label({ step: "uploading", fraction: 0.424, failedStep: null })).toBe("Uploading 42%");
  expect(label({ step: "uploading", fraction: null, failedStep: null })).toBe("Uploading");
  expect(label({ step: "ready", fraction: 1, failedStep: null })).toBe("Ready");
  expect(label({ step: "failed", fraction: null, failedStep: "aligning" })).toBe(
    "Alignment failed",
  );
  expect(label({ step: "failed", fraction: null, failedStep: "meshing" })).toBe("Mesh failed");
  expect(
    label({ step: "failed", fraction: null, failedStep: "meshing", error: "Scan again" }),
  ).toBe("Scan again");
  expect(label({ step: "failed", fraction: null, failedStep: null })).toBe("Failed");
  expect(dollars([1, 3])).toBe("$1–3");
  expect(dollars([0.5, 1.5])).toBe("$0.5–1.5");
  expect(dollars([2, 2])).toBe("$2");
});

test("the upload label uses confirmed bytes, decimal MB/s and the phone's rounding", () => {
  const sample = at("uploading", {
    fraction: 0.42,
    confirmedBytes: 630_000_000,
    totalBytes: 1_500_000_000,
    bytesPerSecond: 6_100_000,
  });
  render(<ScanStatus {...base} progress={sample} />);
  expect(
    screen.getByRole("status", {
      name: "Uploading 42% · 6.1 MB/s · 3\u00a0min\u00a0left",
    }),
  ).toBeVisible();
  expect(label({ ...sample, fraction: 0.999, confirmedBytes: 1_498_500_000 })).toBe(
    "Uploading 99% · 6.1 MB/s · 1\u00a0s\u00a0left",
  );
  expect(label({ ...sample, bytesPerSecond: 0 })).toBe("Uploading 42%");
  expect(label({ ...sample, step: "aligning" })).toBe("Aligning photos 42%");
});

test("a build's stage shows its own fraction, time left and pace", () => {
  const job = at("meshing", {
    fraction: 0.1,
    stages: ["aligning", "first", "final"],
    stage: "first",
    stageFraction: 0.4,
    remainingS: 130,
    pace: "running",
  });
  const { container, rerender } = render(<ScanStatus {...base} progress={job} />);
  expect(
    screen.getByRole("status", {
      name: "First model 40% · 3\u00a0min\u00a0left",
    }),
  ).toBeVisible();
  expect(container.querySelector(".scan-meter i")).toHaveStyle({ transform: "scaleX(0.4)" });
  expect(screen.getByRole("status")).toHaveAccessibleDescription(
    "Aligning photos, First model, Final model",
  );
  expect(screen.getByRole("status").textContent).toBe("Building");
  expect(label({ ...job, remainingS: 20 })).toBe("First model 40% · 20\u00a0s\u00a0left");
  expect(label({ ...job, remainingS: null })).toBe("First model 40%");
  expect(label({ ...job, remainingS: null, pace: "slow" })).toBe("First model 40% · slow");
  expect(label({ ...job, pace: "restarting" })).toBe("Restarting");
  expect(label({ ...job, pace: "waiting" })).toBe("Waiting to start");
  // Nobody can tell how far: no number and no meter.
  rerender(<ScanStatus {...base} progress={{ ...job, stageFraction: null, remainingS: null }} />);
  expect(screen.getByRole("status", { name: "First model" })).toBeVisible();
  expect(container.querySelector(".scan-meter")).toBeNull();
  // A build with no first model has no such step.
  rerender(
    <ScanStatus
      {...base}
      progress={{ ...job, stages: ["aligning", "final"], stage: "final", stageFraction: 0.7 }}
    />,
  );
  expect(screen.getByRole("status")).toHaveAccessibleDescription("Aligning photos, Final model");
  expect(screen.getByRole("status")).toHaveAccessibleName("Final model 70% · 3\u00a0min\u00a0left");
});

test("a second scan waits for its own reading", async () => {
  vi.stubGlobal("fetch", (url: string) =>
    url.endsWith("/one/progress")
      ? Promise.resolve(Response.json(at("ready")))
      : new Promise<Response>(() => undefined),
  );
  try {
    const { result, rerender } = renderHook((scan: string) => useScanProgress("room", scan, true), {
      initialProps: "one",
    });
    await waitFor(() => expect(result.current.progress?.step).toBe("ready"));
    rerender("two");
    expect(result.current.progress).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});
