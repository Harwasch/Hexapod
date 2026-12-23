import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Tapo } from "./Tapo";

afterEach(() => vi.unstubAllGlobals());
test("pairing stays out of the URL and revoke targets this place", async () => {
  const code = crypto.randomUUID();
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ code, seconds: 180 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", request);
  const view = render(<Tapo id="studio" paired={false} />);
  fireEvent.click(screen.getByText("Pair Tapo"));
  expect(await screen.findByLabelText("Pairing code")).toHaveValue(code);
  expect(screen.getByText(/WorldOps Bridge/)).toBeVisible();
  expect(screen.getByText(/Paste code/)).toBeVisible();
  expect(request).toHaveBeenCalledWith(
    "/api/v1/scenes/studio/tapo",
    expect.objectContaining({ method: "POST" }),
  );
  view.rerender(<Tapo id="studio" paired />);
  expect(screen.queryByLabelText("Pairing code")).toBeNull();
  fireEvent.click(screen.getByText("Revoke Tapo"));
  expect(request).toHaveBeenLastCalledWith(
    "/api/v1/scenes/studio/tapo",
    expect.objectContaining({ method: "DELETE" }),
  );
});
