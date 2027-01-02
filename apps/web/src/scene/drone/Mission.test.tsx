import { render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { Vector3 } from "three";
import { expect, it, vi } from "vitest";
import { Mission } from "./Mission";
import { watch } from "./watch";

vi.mock("./watch", () => ({ watch: vi.fn() }));
vi.mock("./MissionAreas", () => ({ Areas: () => null }));

it("keeps the area count until the same leg has landed", () => {
  const scan = { id: "visit", sensorId: "neo", pose: [0, 0, 0, 0, 0, 0, 1] };
  vi.mocked(watch).mockImplementation((_scene, _scan, _flight, show) => {
    show({
      scan: scan.id,
      leg: 0,
      zones: [
        {
          id: "a",
          kind: "done",
          name: "Lounge",
          outline: [
            [0, 0],
            [1, 0],
            [0, 1],
          ],
          error: 0.04,
        },
      ],
    });
    return () => undefined;
  });
  type Props = ComponentProps<typeof Mission>;
  const session = {
    state: { store: { getState: () => ({ scans: [scan] }) } },
  } as unknown as Props["session"];
  const position = new Vector3();
  const fit = {
    mode: () => "room",
    watch: () => () => undefined,
    follow: vi.fn(),
    reset: vi.fn(),
  } as unknown as Props["fit"];
  function mission(landed: boolean, leg: number) {
    const flight = {
      id: scan.sensorId,
      latest: { drone: { leg } },
      landed,
    } as Props["flight"];
    return (
      <Mission
        scene="studio"
        host={document.body}
        session={session}
        fit={fit}
        position={position}
        flight={flight}
        simulated
        time={landed ? undefined : "4 min left"}
      />
    );
  }
  const view = render(mission(false, 0));
  expect(screen.getByRole("status")).toHaveTextContent(/1 of 1 area4 min left$/);
  view.rerender(mission(true, 0));
  expect(screen.getByRole("status")).toHaveTextContent("Done");
  view.rerender(mission(true, 1));
  expect(screen.getByRole("status")).toHaveTextContent(/1 of 1 area$/);
});
