import { fireEvent, render, screen } from "@testing-library/react";
import { PerspectiveCamera, Vector3 } from "three";
import { expect, test, vi } from "vitest";
import type { Context, Layer } from "./layers/layer";
import { MountEditor } from "./MountEditor";
import type { join, Sensor } from "./room";

test("an immediate drag reaches the camera handle while a previous frame is still on the GPU", () => {
  const canvas = document.createElement("canvas");
  canvas.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
  canvas.setPointerCapture = vi.fn();
  canvas.releasePointerCapture = vi.fn();
  const camera = new PerspectiveCamera(55, 4 / 3, 0.025, 150);
  const centre = new Vector3(0, 0.9, 0);
  camera.position.set(6.1, 6.3, 8.2);
  camera.lookAt(centre);
  camera.updateMatrixWorld();
  const placeCamera = vi.fn<ReturnType<typeof join>["placeCamera"]>().mockResolvedValue(undefined);
  const session = {
    placeCamera,
    view: {
      centre: () => centre.toArray(),
      attach: (make: (context: Context) => Layer) => {
        // No renderer pass before the first drag.
        const layer = make({
          camera,
          renderer: { domElement: canvas },
          invalidate: vi.fn(),
        } as unknown as Context);
        return { remove: () => layer.dispose?.() };
      },
    },
  } as unknown as ReturnType<typeof join>;
  const sensor = { id: "camera" } as Sensor;
  const draft: { current: number[] | null } = { current: null };
  const editor = <MountEditor session={session} sensor={sensor} draft={draft} close={vi.fn()} />;
  const { unmount } = render(editor);
  const save = screen.getByRole("button", { name: "Save pose" });
  expect(save).toBeDisabled();
  const pointer = { pointerId: 1, pointerType: "mouse", button: 0, clientX: 400, clientY: 300 };
  fireEvent.pointerDown(canvas, pointer);
  fireEvent.pointerMove(canvas, { ...pointer, button: -1, buttons: 1, clientX: 455, clientY: 320 });
  fireEvent.pointerUp(canvas, pointer);
  expect(save).toBeEnabled();
  const moved = draft.current;
  expect(moved).not.toBeNull();
  unmount();
  render(editor);
  const resumed = screen.getByRole("button", { name: "Save pose" });
  expect(resumed).toBeEnabled();
  fireEvent.click(resumed);
  expect(placeCamera.mock.calls[0]?.[1]).toEqual(moved);
  expect(placeCamera).toHaveBeenCalledOnce();
  expect(placeCamera.mock.calls[0]?.[1].slice(0, 3)).not.toEqual(centre.toArray());
});
