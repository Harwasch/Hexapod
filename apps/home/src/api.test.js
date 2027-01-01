import { afterEach, describe, expect, it, vi } from "vitest";
import { MOST, request, videoLink } from "./api.js";

const said = {
  where: "Outside",
  kind: "Farm",
  size: "1–10 acres",
  place: "1 Main St",
  name: " Ada ",
  email: "a@example.com",
  website: "",
};
const api = (status, body = {}) => {
  const f = vi.fn(async () => Response.json(body, { status }));
  vi.stubGlobal("fetch", f);
  return f;
};
afterEach(() => vi.unstubAllGlobals());

describe("a drone scan request", () => {
  it("goes to our API in words, and brings the private link's token", async () => {
    const f = api(202, { status: "received", video: "t" });
    expect(await request(said)).toBe("t");
    expect(f.mock.calls[0][0]).toBe("https://twin-api.fly.dev/api/v1/scan-requests");
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({
      name: "Ada",
      email: "a@example.com",
      notes: "Drone scan\nOutside: Farm, 1–10 acres",
      address: "1 Main St",
      website: "",
    });
  });

  it("sends nothing when an answer is missing or too long", async () => {
    const f = api(202);
    await expect(request({ ...said, kind: "" })).rejects.toMatchObject({ status: 422 });
    await expect(request({ ...said, place: "x".repeat(201) })).rejects.toThrow();
    expect(f).not.toHaveBeenCalled();
  });

  it("tells a wrong address from a wrong email", async () => {
    api(422, { code: "address" });
    await expect(request(said)).rejects.toMatchObject({ status: 422, code: "address" });
  });

  it("never says it was received when it was not", async () => {
    for (const status of [422, 429, 503]) {
      api(status);
      await expect(request(said)).rejects.toMatchObject({ status });
    }
  });
});

describe("the private link", () => {
  it("asks our API, and says itself when a video is too big", async () => {
    const f = api(200, { received: true });
    expect(await videoLink("status", { token: "t" })).toEqual({ received: true });
    expect(f.mock.calls[0][0]).toBe("https://twin-api.fly.dev/api/v1/scan-requests/video/status");
    expect(f.mock.calls[0][1].body).toBe('{"token":"t"}');
    f.mockClear();
    const big = videoLink("start", { token: "t", size: MOST + 1 });
    await expect(big).rejects.toMatchObject({ status: 413 });
    expect(f).not.toHaveBeenCalled();
  });

  it("takes a token that isn't one for a link that has ended", async () => {
    api(422);
    await expect(videoLink("status", { token: "t" })).rejects.toMatchObject({ status: 404 });
    await expect(videoLink("finish", { token: "t" })).rejects.toMatchObject({ status: 422 });
    api(410);
    await expect(videoLink("start", { token: "t" })).rejects.toMatchObject({ status: 410 });
  });
});
