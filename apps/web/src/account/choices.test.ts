import { afterEach, expect, it, vi } from "vitest";
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});
it("does not start a recording or contact a provider before consent", async () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_DATA_EXPORT", "true");
  vi.stubEnv("VITE_RECORDING_VERSION", "one");
  const confirm = vi.fn(() => false);
  const fetch = vi.fn(async () =>
    Response.json({ placeId: "demo", key: "sample", expiresAt: "2030-01-01" }),
  );
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("confirm", confirm);
  const { startGuest } = await import("../scene/guest");
  await expect(startGuest()).rejects.toThrow();
  expect(fetch).not.toHaveBeenCalled();
  confirm.mockReturnValue(true);
  await startGuest();
  expect(fetch).toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({ headers: expect.objectContaining({ "X-Recording-Consent": "one" }) }),
  );
});
it("asks each provider independently and posts only affirmative decisions", async () => {
  const { chooseProviders } = await import("./choices");
  const save = vi.fn(async () => {});
  const ask = vi.fn((name: string) => name.includes("OpenAI"));
  await chooseProviders(
    {
      provider: { name: "Anthropic", enabled: false },
      openai: { name: "OpenAI", enabled: false },
      drawProvider: { name: "World Labs", enabled: false },
    },
    ["provider", "openai", "drawProvider"],
    save,
    ask,
  );
  expect(ask.mock.calls.flat()).toEqual(["Allow Anthropic?", "Allow OpenAI?", "Allow World Labs?"]);
  expect(save.mock.calls).toEqual([["openai"]]);
});
