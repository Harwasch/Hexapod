import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { AddDevice } from "./AddDevice";
import { SignIn } from "./SignIn";

test.each([undefined, false, true])(
  "Tapo stays available when the API reports browser capture %s",
  (flag) => {
    render(<AddDevice id="room" paired={false} browserCameraEnabled={flag} />);
    fireEvent.click(screen.getByText("Device"));
    fireEvent.click(screen.getByText("Camera"));
    expect(screen.getByText("Pair Tapo")).toBeInTheDocument();
    const link = screen.queryByText("Browser camera");
    if (flag === true) expect(link).toHaveAttribute("href", "camera.html#room");
    else expect(link).toBeNull();
  },
);

test("bridge approval cannot sign in with a viewer's phone-paired browser", () => {
  render(<SignIn retry={vi.fn()} ownerOnly />);
  expect(screen.queryByText("Use phone")).toBeNull();
  expect(screen.queryByText("Pair this browser")).toBeNull();
});
