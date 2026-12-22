// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { test, expect, vi } from "vitest";
import { AgentPanel } from "./AgentPanel";

test("shows the ratchet and queues a nudge through the authenticated room client", async () => {
  const read = vi
    .fn()
    .mockResolvedValue({
      steps: [{ action: "blocked", reason: "quota" }],
      versions: [{ version: 3, score: { psnr: 24, lpips: 0.31, depthMm: 22 } }],
    });
  render(<AgentPanel read={read} items={[]} close={vi.fn()} />);
  fireEvent.click(screen.getByText("Agent"));
  expect(await screen.findByText("blocked quota")).toBeTruthy();
  expect(screen.getByText(/LPIPS 0.310/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Nudge"), { target: { value: " Fix lamp " } });
  fireEvent.click(screen.getByRole("button", { name: "Queue nudge" }));
  expect(read).toHaveBeenCalledWith("/agent/tasks", { text: "Fix lamp" });
});
