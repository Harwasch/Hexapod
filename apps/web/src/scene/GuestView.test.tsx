import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Sensor } from "./room";
import type { Snapshot } from "./store";

type Update = (name: string, list: Sensor[], state: string, scene: Snapshot["scene"]) => void;
const room = vi.hoisted(() => ({ update: null as Update | null, elements: [] as object[] }));
vi.mock("./room", () => ({
  join: (_host: unknown, _initial: unknown, update: Update) => {
    room.update = update;
    return {
      state: { store: { getState: () => ({ elements: room.elements }) } },
      view: { cutaway: vi.fn(), visible: vi.fn(), look: vi.fn(), reset: vi.fn() },
      dispose: vi.fn(),
    };
  },
}));
const claim = vi.hoisted(() => vi.fn<(guest: object) => Promise<void>>());
vi.mock("./guest", () => ({ claimGuest: claim, keepGuest: vi.fn(), forgetGuest: vi.fn() }));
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
  vi.unstubAllGlobals();
  useSettings.getState().set({ writeToken: "" });
});

test("a computer shows the code, then the scan, then offers to save it", () => {
  render(<GuestView initial={initial} guest={guest} onFailure={vi.fn()} />);
  expect(screen.getByAltText("code")).toBeInTheDocument();
  // The phone arrived: the code is done, and nothing can be saved under it yet.
  act(() => room.update!("", phone(true), "Online", scene));
  expect(screen.queryByAltText("code")).toBeNull();
  room.elements = [{ layer: "photo", class: "keyframe" }];
  act(() => room.update!("", phone(true), "Online", { ...scene, version: 1 }));
  expect(screen.queryByText(SAVE)).toBeNull();
  act(() => room.update!("", phone(false), "Online", { ...scene, version: 1 }));
  expect(screen.getByText(SAVE)).toBeInTheDocument();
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
