import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Tapo } from "./Tapo";

afterEach(() => vi.unstubAllGlobals());
test("pairing stays out of the URL and revoke targets this place", async () => {
  const code = crypto.randomUUID();
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ code, seconds: 120 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", request);
  const view = render(<Tapo id="studio" paired={false} />);
  fireEvent.click(screen.getByText("Pair Tapo"));
  expect(await screen.findByLabelText("Pairing code")).toHaveValue(code);
  expect(screen.getByText("2 min")).toBeVisible();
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

import { BridgeApproval } from "./BridgeApproval";

test.each([true, false])("the operator chooses the place and approves=%s once", async (approve) => {
  const requestId = "z".repeat(43);
  const request = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({
        computer: "Kitchen-PC",
        word: "Pine-234",
        ageSeconds: 483,
        differentNetwork: false,
      }),
    )
    .mockResolvedValueOnce(
      Response.json([
        { id: "a", name: "Yard" },
        { id: "b", name: "Studio" },
      ]),
    )
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", request);
  render(<BridgeApproval requestId={requestId} signIn={vi.fn()} />);
  expect(await screen.findByText("Pine-234")).toBeVisible();
  expect(screen.getByText("Kitchen-PC")).toBeVisible();
  fireEvent.click(screen.getByText("Studio"));
  expect(screen.getByText("Add this camera bridge to Studio?")).toBeVisible();
  expect(screen.getByText("Requested 8 min 3 s ago")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(
    approve
      ? screen.getByRole("checkbox", { name: /The word matches.*Add bridge/ })
      : screen.getByText("Deny"),
  );
  expect(await screen.findByText(approve ? "Approved" : "Denied")).toBeVisible();
  expect(request).toHaveBeenLastCalledWith(
    "/api/v1/scenes/b/tapo/device",
    expect.objectContaining({
      body: JSON.stringify({
        requestId,
        approve,
        wordMatches: approve,
        confirmDifferentNetwork: false,
      }),
    }),
  );
  expect(screen.queryByText("Add")).toBeNull();
});

function preview(differentNetwork: boolean, status = 204) {
  const request = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({ computer: "Studio PC", word: "Pine-235", ageSeconds: 30, differentNetwork }),
    )
    .mockResolvedValueOnce(Response.json([{ id: "b", name: "Studio" }]))
    .mockResolvedValueOnce(new Response(null, { status }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", request);
  render(<BridgeApproval requestId={"z".repeat(43)} signIn={vi.fn()} />);
  return request;
}

test("a different network needs a word check and a second explicit confirmation", async () => {
  const request = preview(true);
  expect(await screen.findByRole("alert")).toHaveTextContent(/different network/i);
  expect(screen.getByText("Studio PC")).toBeVisible();
  expect(screen.getByText("Requested 30 s ago")).toBeVisible();
  const check = screen.getByRole("checkbox", { name: "The word matches" });
  expect(screen.queryByRole("button", { name: "Confirm and add bridge" })).toBeNull();
  fireEvent.click(check);
  expect(request).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: "Confirm and add bridge" }));
  expect(await screen.findByText("Approved")).toBeVisible();
  expect(request).toHaveBeenLastCalledWith(
    "/api/v1/scenes/b/tapo/device",
    expect.objectContaining({
      body: JSON.stringify({
        requestId: "z".repeat(43),
        approve: true,
        wordMatches: true,
        confirmDifferentNetwork: true,
      }),
    }),
  );
});

test("a network change during approval still requires confirmation", async () => {
  const request = preview(false, 428);
  fireEvent.click(await screen.findByRole("checkbox"));
  expect(await screen.findByRole("alert")).toHaveTextContent(/different network/i);
  expect(request).toHaveBeenCalledTimes(3);
  fireEvent.click(screen.getByRole("button", { name: "Confirm and add bridge" }));
  expect(await screen.findByText("Approved")).toBeVisible();
});

test("a paired place rejects a second bridge", async () => {
  preview(false, 409);
  fireEvent.click(await screen.findByRole("checkbox"));
  expect(await screen.findByRole("status")).toHaveTextContent("Already paired");
});
