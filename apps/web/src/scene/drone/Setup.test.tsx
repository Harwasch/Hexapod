import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AddDevice } from "../AddDevice";
import type { Sensor } from "../room";
import Setup from "./Setup";

const sensor = {
  id: "camera",
  name: "Neo 2",
  simulated: true,
  drone: { scan: "visit" },
} as Sensor;
const area = {
  id: "sofa",
  name: "Lounge",
  error: 0.04,
  source: "spin",
  outline: [
    [-0.85, -2.6],
    [1, -2.6],
    [1, 0.6],
    [-0.85, 0.6],
  ],
};
const shown = { scan: [area], order: ["sofa"], detail: "standard", heightLimit: 2, avoid: [] };
const plan = {
  revision: "one",
  shown,
  candidates: [area],
  phoneNorth: null,
  heightLimit: 3,
  reviewed: false,
};

afterEach(() => vi.unstubAllGlobals());

it("keeps the cab8a80df camera picker unchanged without a drone offer", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  const { container } = render(<AddDevice id="studio" paired={false} camera />);
  fireEvent.click(screen.getByRole("button", { name: "Camera" }));
  const picker = container.querySelector("dialog");
  if (!picker) throw Error("No picker");
  expect(picker).not.toHaveAttribute("data-drones");
  expect([...picker.querySelectorAll("button")].map((b) => b.ariaLabel ?? b.textContent)).toEqual([
    "Camera",
    "Close",
    "Pair Tapo",
  ]);
  expect(container.querySelector(".flight-devices")).toBeNull();
  expect(request).not.toHaveBeenCalled();
});

it.each(["confirmed", "changed", "invalid"])(
  "only a separate tap submits the reviewed revision (%s)",
  async (outcome) => {
    const saved = { ...plan, revision: "two" };
    const reply = outcome === "invalid" ? { ...saved, shown: { ...shown, heightLimit: 4 } } : saved;
    const request = vi
      .fn()
      .mockResolvedValueOnce(Response.json(plan))
      .mockResolvedValueOnce(Response.json(reply.shown))
      .mockResolvedValueOnce(Response.json(reply))
      .mockResolvedValueOnce(
        outcome === "confirmed"
          ? Response.json({ ...saved, reviewed: true })
          : new Response(null, { status: 409 }),
      );
    vi.stubGlobal("fetch", request);
    const close = vi.fn();
    render(<Setup scene="studio" drones={[sensor]} close={close} />);
    fireEvent.click(screen.getByRole("button", { name: /Neo 2/ }));
    fireEvent.change(await screen.findByLabelText("What to scan"), {
      target: { value: "Scan the lounge" },
    });
    fireEvent.click(screen.getByText("Review outline"));
    if (outcome === "invalid") {
      expect(await screen.findByText("Plan unavailable")).toBeVisible();
      expect(screen.queryByText("Confirm outline")).toBeNull();
      return;
    }
    const confirm = await screen.findByRole("button", { name: "Confirm outline" });
    expect(request).toHaveBeenCalledTimes(3);
    expect(request).toHaveBeenNthCalledWith(
      2,
      "/api/v1/scenes/studio/mission",
      expect.objectContaining({
        body: JSON.stringify({
          scanId: "visit",
          instruction: "Scan the lounge",
          candidates: [area],
          phoneNorth: null,
          heightLimit: 3,
        }),
      }),
    );
    const map = screen.getByRole("img", { name: "Scan outline" });
    expect(map.querySelector('[data-kind="scan"]')).toHaveAttribute(
      "points",
      "-0.85,-2.6 1,-2.6 1,0.6 -0.85,0.6",
    );
    fireEvent.click(confirm);
    expect(request).toHaveBeenNthCalledWith(
      4,
      "/api/v1/scenes/studio/mission/visit/outline",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ revision: "two", shown }),
      }),
    );
    expect(
      await screen.findByText(
        outcome === "confirmed" ? "Confirmed" : "Outline changed or unavailable",
      ),
    ).toBeVisible();
    expect(close).not.toHaveBeenCalled();
    if (outcome === "confirmed") {
      fireEvent.click(screen.getByRole("button", { name: "View place" }));
      expect(close).toHaveBeenCalledOnce();
    }
  },
);

it("reuses the camera dialog while the phone registers and supplies its outlines", async () => {
  const request = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json(null))
    .mockResolvedValueOnce(Response.json(plan));
  vi.stubGlobal("fetch", request);
  const view = render(<AddDevice id="studio" paired={false} camera drones={[]} />);
  fireEvent.click(screen.getByText("Camera"));
  screen.getByRole("dialog", { hidden: true }).setAttribute("open", "");
  expect(screen.getByRole("dialog")).toHaveAttribute("data-drones");
  fireEvent.click(screen.getByText("Drone"));
  expect(await screen.findByText("Waiting for drone")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
  view.rerender(<AddDevice id="studio" paired={false} camera drones={[sensor]} />);
  fireEvent.click(screen.getByRole("button", { name: /Neo 2/ }));
  expect(await screen.findByText("Waiting for outline")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(await screen.findByLabelText("What to scan")).toBeVisible();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls.every(([, init]) => !init?.method)).toBe(true);
});
