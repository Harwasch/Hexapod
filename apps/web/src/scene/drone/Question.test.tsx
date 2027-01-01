import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { Zone } from "./areas";
import { Question, Receipt, Passage, LeftOver } from "./Question";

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
it("keeps an exact concave outline, error and bounds alongside the three decisions", () => {
  const answer = vi.fn();
  const { container } = render(<Question {...props} answer={answer} />);
  expect(container.querySelector("polygon")).toHaveAttribute("points", "-5,1 13,1 5,3 -5,7");
  expect(screen.getByText("Simulated")).toBeVisible();
  expect(screen.getByText("±15 cm")).toBeVisible();
  expect(screen.getByText("2–4 m")).toBeVisible();
  expect(screen.getByLabelText("Battery cost")).toHaveTextContent("−7%");
  expect(screen.getByText(area.name)).toBeVisible();
  expect(screen.getAllByRole("button")).toHaveLength(3);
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
it("reports a decision on the other screen without implying that flight changed", () => {
  render(<Receipt phoneDecided choice="notNow" />);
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

it("requires a picture for an opening and keeps the next step separate from permission", () => {
  const answer = vi.fn();
  const { rerender } = render(<Question {...props} opening="door" answer={answer} />);
  expect(screen.getByRole("region", { name: "Scan the next room too?" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Scan it too" }));
  expect(answer).not.toHaveBeenCalled();
  rerender(<Question {...props} opening="gate" picture="/door" answer={answer} />);
  expect(screen.getByRole("region", { name: "Scan beyond the gate?" })).toBeVisible();
  const door = {
    target: "second",
    opening: "door" as const,
    name: "Room 2",
    state: "waiting" as const,
  };
  rerender(<Passage area={door} />);
  expect(screen.getByRole("status")).toHaveTextContent("Waiting · Room 2");
  rerender(<Passage area={{ ...door, state: "cantFit" }} />);
  expect(screen.getByRole("status")).toHaveTextContent("Can't fit through this door");
  rerender(<LeftOver areas={[door, { ...door, target: "third", name: "Room 3" }]} />);
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  expect(screen.queryByRole("button")).toBeNull();
});
