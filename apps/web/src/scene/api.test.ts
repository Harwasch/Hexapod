import { afterEach, expect, test, vi } from "vitest";
import { useSettings } from "@/state/settings";
import { failure, getAgentEnabled, sceneBase, setAgentEnabled } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("the place switch authenticates reads and sends a literal false by PUT", async () => {
  const token = crypto.randomUUID();
  vi.spyOn(useSettings, "getState").mockReturnValue({
    ...useSettings.getState(),
    writeToken: token,
  });
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ enabled: true }))
    .mockResolvedValueOnce(Response.json({ enabled: false }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }));
  vi.stubGlobal("fetch", request);
  const url = sceneBase("my/place") + "/agent/enabled";
  const headers = { Authorization: "Bearer " + token };
  const { signal } = new AbortController();
  expect(await getAgentEnabled("my/place", signal)).toEqual({ enabled: true });
  expect(request).toHaveBeenCalledWith(url, { signal, headers, cache: "no-store" });
  expect(await setAgentEnabled("my/place", false, signal)).toEqual({ enabled: false });
  expect(request).toHaveBeenCalledWith(url, {
    method: "PUT",
    signal,
    headers: { ...headers, "Content-Type": "application/json" },
    body: '{"enabled":false}',
  });
  expect(await setAgentEnabled("my/place", true).catch(failure)).toBe("token");
});
