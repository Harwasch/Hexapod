import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Sensor } from "./room";
import type { Snapshot } from "./store";

type Update = (name: string, list: Sensor[], state: string, scene: Snapshot["scene"]) => void;
const room = vi.hoisted(() => ({
  update: null as Update | null,
  elements: [] as object[],
  grid: vi.fn(),
  look: vi.fn(),
}));
vi.mock("./room", () => ({
  join: (_host: unknown, _initial: unknown, update: Update) => {
    room.update = update;
    return {
      state: { store: { getState: () => ({ elements: room.elements }) } },
      view: {
        cutaway: vi.fn(),
        visible: vi.fn(),
        look: room.look,
        grid: room.grid,
        reset: vi.fn(),
      },
      dispose: vi.fn(),
    };
  },
}));
const claim = vi.hoisted(() => vi.fn<(guest: object) => Promise<void>>());
const forget = vi.hoisted(() => vi.fn());
const usable = vi.hoisted(() => vi.fn<(guest: object) => Promise<boolean>>());
vi.mock("./guest", () => ({
  claimGuest: claim,
  guestUsable: usable,
  keepGuest: vi.fn(),
  forgetGuest: forget,
}));
vi.mock("./PhoneCode", () => ({ PhoneCode: () => <img alt="code" /> }));

import { useSettings } from "@/state/settings";
import { SceneError } from "./api";
import GuestView from "./GuestView";

const scene = { id: "p1", name: "My scan", version: 0 } as Snapshot["scene"];
const initial = { scene, elements: [], events: [], sensors: [] } as unknown as Snapshot;
const guest = { placeId: "p1", key: "wo_pk_v", until: Date.now() + 1e6 };
const phone = (fresh: boolean) => [{ id: "s", fresh }] as Sensor[];
const SAVE = "Save and get the detailed scan";

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  room.elements = [];
  history.replaceState(null, "", "/scan#p1");
});
afterEach(() => {
  claim.mockReset();
  usable.mockReset();
  forget.mockReset();
  vi.unstubAllGlobals();
  useSettings.getState().set({ writeToken: "" });
});

test("a computer shows the code, then the scan, then offers to save it", () => {
  render(<GuestView initial={initial} guest={guest} onFailure={vi.fn()} />);
  expect(screen.getByAltText("code")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Account" }));
  expect(screen.getByRole("link", { name: "Report" })).toHaveAttribute(
    "href",
    expect.stringContaining("/report?place=p1"),
  );
  expect(screen.getByRole("link", { name: "Privacy" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Terms" })).toBeVisible();
  // The phone arrived: the code is done, and nothing can be saved under it yet.
  act(() => room.update!("", phone(true), "Online", scene));
  expect(screen.queryByAltText("code")).toBeNull();
  room.elements = [{ layer: "photo", class: "keyframe" }];
  act(() => room.update!("", phone(true), "Online", { ...scene, version: 1 }));
  expect(screen.queryByText(SAVE)).toBeNull();
  act(() => room.update!("", phone(false), "Online", { ...scene, version: 1 }));
  expect(screen.getByText(SAVE)).toBeInTheDocument();
});

test.each([0, 1])(
  "reopening a stopped visit at version %i waits for its first surface",
  (version) => {
    const saved = { ...scene, version, scanId: "visit", stoppedAt: new Date().toISOString() };
    render(<GuestView initial={{ ...initial, scene: saved }} guest={guest} onFailure={vi.fn()} />);
    act(() => room.update!("", [], "Online", saved));
    expect(screen.queryByAltText("code")).toBeNull();
    expect(screen.getByRole("status", { name: "Building your scan" })).toHaveTextContent(
      "Building your scan",
    );
    expect(screen.getByText(SAVE)).toBeEnabled();
    room.elements = [{ layer: "mesh" }];
    act(() => room.update!("", [], "Online", saved));
    expect(screen.queryByRole("status", { name: "Building your scan" })).toBeNull();
    const walls = screen.getByRole("switch", { name: "Show walls", checked: false });
    expect(walls).toBeVisible();
    expect(walls).toHaveAttribute("title", "Show walls");
    fireEvent.click(walls);
    expect(screen.getByRole("switch", { name: "Hide walls", checked: true })).toBe(walls);
    expect(walls).toHaveAttribute("title", "Hide walls");
  },
);

test("the phone frames the whole scan after Stop without a construction grid", () => {
  let step: FrameRequestCallback;
  vi.stubGlobal("requestAnimationFrame", (next: FrameRequestCallback) => {
    step = next;
    return 1;
  });
  const { container } = render(
    <GuestView initial={initial} guest={null} still="" onFailure={vi.fn()} />,
  );
  const stage = container.querySelector(".stage")!;
  let portrait = false;
  Object.defineProperties(stage, {
    clientWidth: { get: () => (portrait ? 390 : 1440) },
    clientHeight: { get: () => (portrait ? 844 : 900) },
  });
  room.elements = [{ layer: "mesh", class: "chunk", bounds: [-2.5, 0, -2.3, 2.5, 2.6, 2.3] }];
  act(() => room.update!("", phone(false), "Online", { ...scene, version: 1 }));
  const now = performance.now();
  step!(now);
  const [wideEye, wideTarget] = room.look.mock.lastCall as [number[], number[]];
  const wideDistance = Math.hypot(...wideEye.map((v, i) => v - wideTarget[i]!));
  expect(2 * wideDistance * Math.tan((22 * Math.PI) / 180)).toBeGreaterThan(
    Math.hypot(5, 2.6, 4.6),
  );
  expect(wideTarget[1]).toBeLessThan(2.6 / 2);
  portrait = true;
  window.dispatchEvent(new Event("resize"));
  step!(now + 16);
  const [eye, target] = room.look.mock.lastCall as [number[], number[]];
  const distance = Math.hypot(...eye.map((v, i) => v - target[i]!));
  // At the scan centre there must be room for its full diagonal, even in portrait.
  const width = (2 * distance * Math.tan((22 * Math.PI) / 180) * 390) / 844;
  expect(width).toBeGreaterThanOrEqual(Math.hypot(5, 2.6, 4.6));
  expect(room.grid).toHaveBeenCalledWith(false);
});

test("saving asks who it is for, and waits for the upload", async () => {
  let stored: () => void = vi.fn();
  const finish = vi.fn(() => new Promise<void>((resolve) => (stored = resolve)));
  const sending = { fraction: 0.4, finish };
  const view = render(
    <GuestView initial={initial} guest={guest} still="" sending={sending} onFailure={vi.fn()} />,
  );
  expect(screen.getByRole("progressbar", { name: "Uploading 40%" })).toHaveTextContent("Uploading");
  expect(screen.getByRole("link", { name: "Scan more" })).toHaveAttribute("href", "/scan");
  fireEvent.click(screen.getByText(SAVE));
  expect(screen.getByText("Save your scan")).toBeInTheDocument();
  expect(claim).not.toHaveBeenCalled();
  view.unmount();

  useSettings.getState().set({ writeToken: "mine" });
  claim.mockRejectedValue(new SceneError(429));
  render(
    <GuestView initial={initial} guest={guest} still="" sending={sending} onFailure={vi.fn()} />,
  );
  fireEvent.click(screen.getByText(SAVE));
  await act(() => Promise.resolve());
  expect(claim).not.toHaveBeenCalled();
  stored();
  await waitFor(() => expect(claim).toHaveBeenCalledWith(guest));
  // A full account keeps the scan on screen and says why.
  expect(await screen.findByRole("alert")).toHaveTextContent("Your account is full");
  expect(screen.getByText(SAVE)).toBeEnabled();
});

test.each([401, 403])(
  "a refused account (%i) keeps the scan's only key and asks to sign in again",
  async (status) => {
    useSettings.getState().set({ writeToken: "expired" });
    claim.mockRejectedValue(new SceneError(status));
    usable.mockResolvedValue(true);
    render(<GuestView initial={initial} guest={guest} still="" onFailure={vi.fn()} />);
    fireEvent.click(screen.getByText(SAVE));
    expect(await screen.findByRole("dialog", { name: "Save your scan" })).toBeInTheDocument();
    expect(usable).toHaveBeenCalledWith(guest);
    expect(forget).not.toHaveBeenCalled();
  },
);

test("a scan already saved from the other screen lets go of its key", async () => {
  const replace = vi.fn();
  vi.stubGlobal("location", { pathname: "/scan", search: "", hash: "", href: "", replace });
  useSettings.getState().set({ writeToken: "mine" });
  claim.mockRejectedValue(new SceneError(401));
  usable.mockResolvedValue(false);
  render(<GuestView initial={initial} guest={guest} still="" onFailure={vi.fn()} />);
  fireEvent.click(screen.getByText(SAVE));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/scene.html#p1"));
  expect(forget).toHaveBeenCalledOnce();
});

test("an owner can return to the same scan without putting the key in the link", () => {
  const finish = vi.fn();
  const view = render(
    <GuestView
      initial={initial}
      guest={null}
      still=""
      sending={{ fraction: 0, finish }}
      onFailure={vi.fn()}
    />,
  );
  expect(screen.getByRole("status", { name: "Uploading" })).not.toHaveAttribute("aria-valuenow");
  expect(screen.queryByRole("link", { name: "Scan more" })).toBeNull();
  view.rerender(
    <GuestView
      initial={initial}
      guest={null}
      still=""
      sending={{ fraction: 1, finish }}
      onFailure={vi.fn()}
    />,
  );
  expect(screen.getByRole("link", { name: "Scan more" })).toHaveAttribute("href", "/scan#p1");
  expect(screen.getByRole("button", { name: "Open scan" })).toBeEnabled();
});

test("a failed build after upload offers Scan again in the same place", async () => {
  const request = vi.fn(() =>
    Promise.resolve(
      Response.json({
        step: "failed",
        failedStep: "aligning",
        updatedAt: new Date().toISOString(),
      }),
    ),
  );
  vi.stubGlobal("fetch", request);
  render(
    <GuestView
      initial={{
        ...initial,
        scene: { ...scene, scanId: "scan", stoppedAt: new Date().toISOString() },
      }}
      guest={null}
      still=""
      sending={{ fraction: 1, finish: vi.fn() }}
      onFailure={vi.fn()}
    />,
  );
  expect(await screen.findByText("Scan failed")).toHaveAccessibleDescription("Alignment failed");
  expect(await screen.findByRole("link", { name: "Scan again" })).toHaveAttribute(
    "href",
    "/scan#p1",
  );
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  expect(screen.getByRole("button", { name: "Open scan" })).toBeEnabled();
});
