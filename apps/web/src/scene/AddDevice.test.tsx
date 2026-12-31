import * as api from "./api";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { EmptyRoom } from "./EmptyRoom";
import { AddDevice } from "./AddDevice";
import { SignIn } from "./SignIn";

test.each([null, { test: true, guest: false }, { test: false, guest: false }])(
  "one code for any phone, and Tapo stays available, with browser scanning %j",
  async (offer) => {
    const reply = Promise.resolve(offer);
    const request = vi.spyOn(api, "browserCamera").mockReturnValue(reply);
    const posted = vi.fn((url: string) => Promise.resolve(new Response(url, { status: 503 })));
    vi.stubGlobal("fetch", posted);
    try {
      render(<AddDevice id="room" paired={false} />);
      fireEvent.click(screen.getByText("Scan"));
      // jsdom lacks showModal. Mirror the browser opening the mounted dialog
      // so its buttons participate in accessible role queries.
      const dialog = screen.getByRole("dialog", { hidden: true });
      if (!HTMLDialogElement.prototype.showModal) dialog.setAttribute("open", "");
      await act(() => reply);
      expect(request).toHaveBeenCalledWith("room", expect.any(AbortSignal));
      expect(screen.queryByRole("button", { name: /^Browser/ })).toBeNull();
      // Where phones may scan in a browser the one code does both; else it is the app's.
      const path = offer ? "/places/room/browser-camera/link" : "/places/room/pairing";
      await waitFor(() =>
        expect(posted.mock.calls.map(([url]) => url)).toEqual([api.apiBase + path]),
      );
      expect(!!screen.queryByRole("link", { name: "Use this camera" })).toBe(!!offer);
      fireEvent.click(screen.getByText("Camera"));
      expect(screen.getByText("Pair Tapo")).toBeInTheDocument();
    } finally {
      request.mockRestore();
      vi.unstubAllGlobals();
    }
  },
);

test("the phone's dialog closes once the phone sends", async () => {
  const request = vi.spyOn(api, "browserCamera").mockResolvedValue(null);
  vi.stubGlobal("fetch", () => Promise.resolve(new Response("", { status: 503 })));
  const view = render(<AddDevice id="room" paired={false} />);
  fireEvent.click(screen.getByText("Scan"));
  await act(() => Promise.resolve());
  expect(screen.getByRole("dialog", { hidden: true })).toBeInTheDocument();
  view.rerender(<AddDevice id="room" paired={false} arriving />);
  expect(screen.queryByRole("dialog", { hidden: true })).toBeNull();
  request.mockRestore();
  vi.unstubAllGlobals();
});

test("with the code in the panel, the dialog adds cameras and asks for no second code", () => {
  const request = vi.spyOn(api, "browserCamera").mockResolvedValue(null);
  render(<AddDevice id="room" paired={false} coded />);
  fireEvent.click(screen.getByText("Camera"));
  expect(screen.queryByText("Phone")).toBeNull();
  expect(screen.getByText("Pair Tapo")).toBeInTheDocument();
  expect(request).not.toHaveBeenCalled();
  request.mockRestore();
});

test("bridge approval cannot sign in with a viewer's phone-paired browser", () => {
  render(<SignIn retry={vi.fn()} ownerOnly />);
  expect(screen.getByLabelText("Write token")).toBeVisible();
  expect(screen.queryByText("Use phone")).toBeNull();
  expect(screen.queryByText("Pair this browser")).toBeNull();
});

test("two room illustrations refer only to their own definitions", () => {
  const { container } = render(
    <>
      <EmptyRoom />
      <EmptyRoom />
    </>,
  );
  const ids = Array.from(container.querySelectorAll("defs [id]"), (node) => node.id);
  expect(new Set(ids).size).toBe(4);
  for (const svg of container.querySelectorAll("svg")) {
    for (const path of svg.querySelectorAll("path[fill]")) {
      const id = path.getAttribute("fill")!.slice(5, -1);
      expect(svg.getElementById(id)).not.toBeNull();
    }
  }
});

test("a phone goes straight to its camera, and to the code where browsers can't scan", async () => {
  const touch = Object.getOwnPropertyDescriptor(navigator, "maxTouchPoints");
  Object.defineProperty(navigator, "maxTouchPoints", { configurable: true, value: 5 });
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const request = vi.spyOn(api, "browserCamera").mockResolvedValue({ test: false });
  try {
    const view = render(<AddDevice id="a room" paired={false} />);
    await act(() => Promise.resolve());
    const scan = screen.getByRole("link", { name: "Scan" });
    expect(scan).toHaveAttribute("href", "camera.html#a%20room");
    view.unmount();
    request.mockResolvedValue(null);
    render(<AddDevice id="room" paired={false} />);
    expect(await screen.findByRole("button", { name: "Scan" })).toBeInTheDocument();
  } finally {
    request.mockRestore();
    vi.unstubAllGlobals();
    if (touch) Object.defineProperty(navigator, "maxTouchPoints", touch);
    else Reflect.deleteProperty(navigator, "maxTouchPoints");
  }
});
