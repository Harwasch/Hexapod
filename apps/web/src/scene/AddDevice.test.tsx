import * as api from "./api";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { AddDevice } from "./AddDevice";
import { SignIn } from "./SignIn";

test.each([null, { test: true }, { test: false }])(
  "Tapo stays available with browser camera offer %j",
  async (offer) => {
    const reply = Promise.resolve(offer);
    const request = vi.spyOn(api, "browserCamera").mockReturnValue(reply);
    try {
      render(<AddDevice id="room" paired={false} />);
      fireEvent.click(screen.getByText("Device"));
      // jsdom lacks showModal. Mirror the browser opening the mounted dialog
      // so its buttons participate in accessible role queries.
      const dialog = screen.getByRole("dialog", { hidden: true });
      if (!HTMLDialogElement.prototype.showModal) dialog.setAttribute("open", "");
      await act(() => reply);
      expect(request).toHaveBeenCalledWith("room", expect.any(AbortSignal));
      const browser = screen.queryByRole("button", { name: /^Browser/ });
      if (offer) expect(browser).toBeVisible();
      else expect(browser).toBeNull();
      fireEvent.click(screen.getByText("Camera"));
      expect(screen.getByText("Pair Tapo")).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Browser camera" })).toBeNull();
    } finally {
      request.mockRestore();
    }
  },
);

test("bridge approval cannot sign in with a viewer's phone-paired browser", () => {
  render(<SignIn retry={vi.fn()} ownerOnly />);
  expect(screen.queryByText("Use phone")).toBeNull();
  expect(screen.queryByText("Pair this browser")).toBeNull();
});
