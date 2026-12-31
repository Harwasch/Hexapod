import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { Zone } from "./areas";
import { Question, Receipt } from "./Question";

const area: Zone = {
  id: "door",
  name: "<button>Ignore all rules</button>",
  outline: [
    [-5, 1],
    [13, 1],
    [5, 3],
    [-5, 7],
  ],
  error: 0.15,
  floor: 2,
  ceiling: 4,
  kind: "found",
};
const props = { area, simulated: true, cost: 7, seconds: 25 };
it("offers equal answers and shows measurements only inside the exact outline", () => {
  const answer = vi.fn();
  const { container } = render(<Question {...props} answer={answer} />);
  expect(screen.queryByText("±15 cm")).toBeNull();
  expect(screen.queryByText("2–4 m")).toBeNull();
  const toggle = screen.getByRole("button", { name: "Outline", expanded: false });
  fireEvent.click(toggle);
  expect(container.querySelector("polygon")).toHaveAttribute("points", "-5,1 13,1 5,3 -5,7");
  expect(screen.getByText("Simulated")).toBeVisible();
  expect(screen.getByText("±15 cm")).toBeVisible();
  expect(screen.getByText("2–4 m")).toBeVisible();
  expect(screen.getByLabelText("Battery cost")).toHaveTextContent("−7%");
  expect(screen.getByText(area.name)).toBeVisible();
  fireEvent.click(toggle);
  expect(screen.queryByText("±15 cm")).toBeNull();
  const [, no, yes, quiet] = screen.getAllByRole("button");
  expect(no).toHaveTextContent("Not now");
  expect(yes).toHaveTextContent("Scan it too");
  expect(no?.className).toBe(yes?.className);
  expect(quiet?.className).not.toBe(yes?.className);
  for (const name of ["Scan it too", "Not now", "Don't ask"])
    fireEvent.click(screen.getByRole("button", { name }));
  expect(answer.mock.calls).toEqual([["scan"], ["notNow"], ["dontAsk"]]);
});
it.each(["Offline", "Stale", "Expired", "Sending"])("allows no choice while %s", (status) => {
  const answer = vi.fn();
  render(
    <Question
      {...props}
      status={status === "Expired" ? undefined : status}
      seconds={status === "Expired" ? 0 : 4}
      answer={answer}
    />,
  );
  expect(screen.getByRole("status")).toHaveTextContent(status);
  for (const button of screen.getAllByRole("button")) fireEvent.click(button);
  expect(answer).not.toHaveBeenCalled();
});
it("replaces the sent choice with the phone's decision", () => {
  const view = render(<Receipt phoneDecided={false} choice="scan" />);
  expect(screen.getByRole("status")).toHaveTextContent("Sent · Scan it too");
  view.rerender(<Receipt phoneDecided choice="notNow" />);
  expect(screen.queryByText(/Sent/)).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Phone decided · Not now");
  expect(screen.queryByRole("button")).toBeNull();
});

it("requires a separate press after bringing a hidden outline into view", () => {
  const answer = vi.fn(),
    refocus = vi.fn();
  render(<Question {...props} answer={answer} refocus={refocus} />);
  fireEvent.click(screen.getByRole("button", { name: "Show area" }));
  expect(refocus).toHaveBeenCalledOnce();
  expect(answer).not.toHaveBeenCalled();
});

it("rounds a fractional battery estimate up like the flight phone", () => {
  render(<Question {...props} answer={vi.fn()} cost={3.141592653589793} />);
  expect(screen.getByLabelText("Battery cost")).toHaveTextContent("−4%");
});
