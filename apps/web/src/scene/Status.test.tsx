import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { Busy, Failed, Offline } from "./Status";

test("each state is an icon with a name, and only a retryable one has a button", () => {
  const retry = vi.fn();
  render(
    <>
      <Busy label="Connecting" />
      <Offline onRetry={retry} />
      <Failed />
    </>,
  );
  expect(screen.getByRole("status", { name: "Connecting" }).querySelector("svg")).not.toBeNull();
  expect(screen.getByLabelText("Offline")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  expect(retry).toHaveBeenCalledOnce();
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("Retry");
  expect(alert.querySelector("svg")).not.toBeNull();
});

test("an offline state without a retry has no button", () => {
  render(<Offline />);
  expect(screen.queryByRole("button")).toBeNull();
});
