import { afterEach, expect, it, vi } from "vitest";
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});
it("does not start a recording or contact a provider before consent", async () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_DATA_EXPORT", "true");
  vi.stubEnv("VITE_RECORDING_VERSION", "stale");
  const confirm = vi.fn(() => false);
  const fetch = vi.fn((url: string, _init: RequestInit) =>
    Promise.resolve(
      Response.json(
        url.endsWith("/privacy/capabilities")
          ? { versions: { recording: "one" } }
          : { placeId: "demo", key: "sample", expiresAt: "2030-01-01" },
      ),
    ),
  );
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("confirm", confirm);
  const { startGuest } = await import("../scene/guest");
  await expect(startGuest()).rejects.toThrow();
  expect(fetch.mock.calls.map(([url]) => url)).toEqual(["/api/v1/privacy/capabilities"]);
  confirm.mockReturnValue(true);
  await startGuest();
  const init = fetch.mock.calls.at(-1)?.[1];
  expect(new Headers(init?.headers).get("X-Recording-Consent")).toBe("one");
});
it("asks each provider independently and posts only affirmative decisions", async () => {
  const { chooseProviders } = await import("./choices");
  const save = vi.fn(() => Promise.resolve());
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

it("keeps the release recording request unchanged when rights are off", async () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_DATA_EXPORT", "false");
  const fetch = vi.fn();
  const confirm = vi.fn();
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("confirm", confirm);
  const { guestRecording, consent, recordingHeaders } = await import("./choices");
  expect(await guestRecording()).toEqual({});
  await consent("recording");
  expect(recordingHeaders()).toEqual({});
  expect(fetch).not.toHaveBeenCalled();
  expect(confirm).not.toHaveBeenCalled();
});

it("asks again after a change to the recording version", async () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_DATA_EXPORT", "true");
  let recording = "old";
  const confirm = vi.fn(() => true);
  vi.stubGlobal("fetch", () => Promise.resolve(Response.json({ versions: { recording } })));
  vi.stubGlobal("confirm", confirm);
  const { guestRecording } = await import("./choices");
  await guestRecording();
  await guestRecording();
  expect(confirm).toHaveBeenCalledTimes(1);
  recording = "new";
  confirm.mockReturnValue(false);
  await expect(guestRecording()).rejects.toThrow();
  expect(confirm).toHaveBeenCalledTimes(2);
});
