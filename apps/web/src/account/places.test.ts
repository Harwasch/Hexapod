import { afterEach, expect, it, vi } from "vitest";
import { placeAccess } from "./places";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});
vi.mock("../scene/account", () => ({ customerToken: () => "jwt", accountReady: () => undefined }));
it("keeps legacy place menus and requests unchanged with organizations off", async () => {
  const send = vi.fn();
  vi.stubGlobal("fetch", send);
  expect(await placeAccess("jwt", "place")).toBe(true);
  expect(send).not.toHaveBeenCalled();
});
it.each(["viewer", "editor", "owner", "unknown"])(
  "only shows trash for owned, editable places as %s",
  async (role) => {
    vi.stubEnv("VITE_ORGANIZATIONS", "true");
    let readOnly = false;
    let suspended = false;
    const send = vi.fn((path: string) =>
      Response.json(
        path.endsWith("/people/me")
          ? { organization: { id: "org", role, readOnly, suspended } }
          : [{ id: "owned" }],
      ),
    );
    vi.stubGlobal("fetch", send);
    expect(await placeAccess("jwt", "shared")).toBe(false);
    expect(await placeAccess("jwt", "owned")).toBe(role === "owner" || role === "editor");
    readOnly = true;
    expect(await placeAccess("jwt")).toBe(false);
    readOnly = false;
    suspended = true;
    expect(await placeAccess("jwt")).toBe(false);
  },
);
