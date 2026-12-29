import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { ScanGuide, type ScanGuideProps } from "./ScanGuide";

const good: ScanGuideProps = {
  recording: true,
  heading: 0,
  pitch: 0,
  turnRate: 0,
  placed: 1,
  track: "good",
  tooDark: false,
};

function scan(initial: Partial<ScanGuideProps> = {}) {
  const { rerender } = render(<ScanGuide {...good} {...initial} />);
  return (sample: Partial<ScanGuideProps>) => rerender(<ScanGuide {...good} {...sample} />);
}

function coverage(n: number) {
  expect(screen.getByRole("img")).toHaveAccessibleName(`${n} of 24 directions covered`);
}

it("announces only the current cue and acknowledges the first 3D picture", () => {
  const update = scan({ track: "starting", placed: 0 });
  const status = screen.getByRole("status");
  expect(status).toHaveAttribute("aria-live", "polite");
  expect(status).toHaveTextContent("Starting");
  coverage(0);
  update({ placed: 0 });
  expect(status).toHaveTextContent("Scanning");
  expect(document.querySelector(".lucide-box")).toBeNull();
  update({ placed: 1 });
  expect(document.querySelector(".lucide-box")).toBeInTheDocument();
  update({ placed: 220 });
  expect(status).toHaveTextContent(/^Scanning$/);
});

it("counts overlapping views once, wraps across zero and fills on a loose sweep", () => {
  const update = scan({ heading: -1 });
  coverage(5);
  update({ heading: 359 });
  coverage(5);
  update({ heading: 15 });
  coverage(6);
  for (const heading of [60, 120, 180, 240, 300]) update({ heading });
  coverage(24);
});

it("neither credits skipped headings nor carries progress or a return point into another scan", () => {
  const update = scan();
  update({ heading: 180 });
  coverage(10);
  update({ recording: false });
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByRole("img")).toBeNull();
  update({ heading: 90, track: "lost" });
  expect(screen.getByRole("status")).toHaveTextContent(/^Go back$/);
  coverage(0);
});

it("warns in either direction and waits for a clear slowdown before resuming", () => {
  const update = scan();
  for (const turnRate of [-45, 40, 35]) {
    update({ heading: 90, turnRate });
    expect(screen.getByRole("status")).toHaveTextContent("Slower");
    coverage(5);
  }
  update({ heading: 90, turnRate: 34 });
  expect(screen.getByRole("status")).toHaveTextContent("Scanning");
  coverage(10);
  update({ heading: 180, turnRate: 65 });
  expect(screen.getByRole("status")).toHaveTextContent("Slower");
  coverage(10);
});

it("prioritizes light, then recovery, and keeps the last usable view through warnings", () => {
  const update = scan();
  update({ heading: 60, tooDark: true });
  update({ heading: 70, tooDark: true, track: "lost", turnRate: 60 });
  expect(screen.getByRole("status")).toHaveTextContent(/^More light$/);
  update({ heading: 80, track: "lost", turnRate: 60 });
  expect(screen.getByRole("status")).toHaveTextContent("Go back left");
  coverage(5);
  update({ heading: 0 });
  expect(screen.getByRole("status")).toHaveTextContent("Scanning");
});

it("points the shortest way back, including tilt and a dead zone", () => {
  const update = scan({ heading: 345 });
  for (const [heading, pitch, words] of [
    [25, 0, "Go back left"],
    [305, 0, "Go back right"],
    [350, -40, "Go back up"],
    [330, 35, "Go back down"],
    [346, 4, "Go back"],
  ] as const) {
    update({ heading, pitch, track: "lost" });
    expect(screen.getByRole("status").textContent).toBe(words);
    coverage(5);
  }
});

it("keeps guidance without inventing coverage when orientation is unavailable", () => {
  const update = scan({ heading: null, pitch: null });
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Scanning");
  update({ heading: null, pitch: null, track: "lost" });
  expect(screen.getByRole("status")).toHaveTextContent(/^Go back$/);
  update({ heading: 90, pitch: null });
  coverage(5);
  update({ heading: NaN, pitch: NaN });
  expect(screen.queryByRole("img")).toBeNull();
  update({ heading: 90, pitch: 20 });
  coverage(5);
  update({ heading: null, pitch: -15, track: "lost" });
  expect(screen.getByRole("status")).toHaveTextContent("Go back up");
});
