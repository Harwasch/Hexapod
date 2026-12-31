import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { ScanStatus } from "./ScanStatus";
import { dollars, label, type ScanProgress } from "./progress";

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

test("recording: Live with a pulsing dot only while data arrives, else Waiting for phone", () => {
  const { rerender, container } = render(
    <ScanStatus {...base} recording arriving progress={null} />,
  );
  expect(screen.getByRole("status")).toHaveTextContent("Live");
  expect(container.querySelector("i.pulse")).not.toBeNull();
  rerender(<ScanStatus {...base} recording progress={null} />);
  expect(screen.getByRole("status")).toHaveTextContent("Waiting for phone");
  expect(container.querySelector("i.pulse")).toBeNull();
  rerender(<ScanStatus {...base} empty progress={null} />);
  expect(screen.getByRole("status")).toHaveTextContent("Waiting for phone");
  rerender(<ScanStatus {...base} progress={null} />);
  expect(screen.queryByRole("status")).toBeNull();
});

test("the step bar marks done, current and next steps", () => {
  render(<ScanStatus {...base} progress={at("meshing", { fraction: 0.5 })} />);
  const bar = screen.getByRole("status", { name: "Final model 50%" });
  const states = [...bar.querySelectorAll("li")].map((li) => [li.textContent, li.dataset.state]);
  expect(states).toEqual([
    ["Uploading", "done"],
    ["Aligning photos", "done"],
    ["First model", "done"],
    ["Final model 50%", "current"],
    ["Ready", "next"],
  ]);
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
  expect([...container.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
    "Uploading",
    "Aligning photos",
    "First model 40% · 3\u00a0min\u00a0left",
    "Final model",
    "Ready",
  ]);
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
  expect(container.querySelectorAll("li")).toHaveLength(4);
  expect(container.querySelector('li[data-state="current"]')).toHaveTextContent("Final model 70%");
});
