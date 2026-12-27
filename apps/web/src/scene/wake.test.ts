import { afterEach, describe, expect, it, vi } from "vitest";
import { useSettings } from "@/state/settings";
import { apiBase, wakeLive } from "./api";

describe("wakeLive", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("posts one wake with the operator token", async () => {
    const fetcher = vi.fn(() => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetcher);
    useSettings.setState({ writeToken: " operator " });
    await wakeLive();
    expect(fetcher).toHaveBeenCalledWith(apiBase + "/live/wake", {
      method: "POST",
      headers: { Authorization: "Bearer operator" },
    });
  });

  it("never throws when the API is away", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new Error("offline"))),
    );
    await expect(wakeLive()).resolves.toBeUndefined();
  });
});
