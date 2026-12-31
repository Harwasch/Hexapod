import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { SensorPanel } from "../SensorPanel";
import type { Sensor, join } from "../room";
import type { Frame } from "./flight";

vi.mock("../usePhoto", () => ({
  usePhoto: () => ({ src: "blob:preview", version: 8, leg: 1, capturedMs: 2000, aspect: 16 / 9 }),
}));

it("enlarges the simulated flight in the usual camera tile and never replays an old leg", () => {
  const enlarge = vi.fn();
  const session = {
    state: { store: { getState: () => ({ scans: [] }) } },
  } as unknown as ReturnType<typeof join>;
  function tile(leg: number, capturedMs: number, expanded = false, cursor: number | null = null) {
    const frame = {
      version: 9,
      class: "keyframe",
      drone: { leg, capturedMs, batteryPercent: 76 },
    } as Frame;
    const sensor = {
      kind: "drone",
      id: "neo",
      name: "Neo 2",
      simulated: true,
      fresh: true,
      drone: { primary: true, label: "Flying", signal: "live", frame },
    } as Sensor;
    return (
      <SensorPanel
        spots={false}
        expanded={expanded}
        enlarge={enlarge}
        dismiss={vi.fn()}
        sensor={sensor}
        members={[sensor]}
        cursor={cursor}
        session={session}
        editing={false}
        edit={vi.fn()}
        hidden={false}
        tint="--camera-1"
      />
    );
  }
  const view = render(tile(1, 2100));
  expect(screen.getByText("Simulated")).toBeVisible();
  expect(screen.getByText("76%")).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent("Flying");
  fireEvent.click(screen.getByRole("button", { name: "Enlarge Neo 2" }));
  expect(enlarge).toHaveBeenCalledOnce();
  view.rerender(tile(1, 2100, true));
  expect(screen.getByRole("article")).toHaveAttribute("data-enlarged", "true");
  expect(screen.getByRole("img", { name: "Neo 2" })).toHaveAttribute("src", "blob:preview");
  expect(screen.queryByLabelText("Sensor details")).toBeNull();
  view.rerender(tile(1, 5200));
  expect(screen.getByRole("status")).toHaveTextContent("Stale");
  expect(screen.queryByLabelText("Live")).toBeNull();
  view.rerender(tile(2, 5300));
  expect(screen.queryByRole("img")).toBeNull();
  view.rerender(tile(1, 2100, false, 2100));
  expect(view.container).toBeEmptyDOMElement();
});
