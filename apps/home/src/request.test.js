import { afterEach, describe, expect, it, vi } from "vitest";
import { onRequestPost } from "../functions/request.js";

const said = {
  where: "Outside",
  kind: "Farm",
  size: "1–10 acres",
  place: "1 Main St",
  name: " Ada ",
  email: "a@example.com",
  website: "",
};
const ask = (body, origin = "https://home.example") =>
  onRequestPost({
    request: new Request("https://home.example/request", {
      method: "POST",
      headers: { Origin: origin },
      body: JSON.stringify(body),
    }),
  });
const api = (status) => {
  const f = vi.fn(async () => Response.json({}, { status }));
  vi.stubGlobal("fetch", f);
  return f;
};
afterEach(() => vi.unstubAllGlobals());

describe("a drone scan request", () => {
  it("goes to our API in words", async () => {
    const f = api(202);
    expect((await ask(said)).status).toBe(202);
    expect(f.mock.calls[0][0]).toBe("https://twin-api.fly.dev/api/v1/scan-requests");
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({
      name: "Ada",
      email: "a@example.com",
      notes: "Drone scan\nOutside: Farm, 1–10 acres\n1 Main St",
      website: "",
    });
  });

  it("sends nothing when an answer is missing, too long or from another site", async () => {
    const f = api(202);
    expect((await ask({ ...said, kind: "" })).status).toBe(400);
    expect((await ask({ ...said, place: "x".repeat(201) })).status).toBe(400);
    expect((await ask(null)).status).toBe(400);
    expect((await ask(said, "https://other.example")).status).toBe(403);
    expect(f).not.toHaveBeenCalled();
  });

  it("never says it was received when it was not", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    api(422);
    expect((await ask(said)).status).toBe(400);
    api(429);
    expect((await ask(said)).status).toBe(502);
    vi.stubGlobal("fetch", async () => {
      throw new Error("offline");
    });
    expect((await ask(said)).status).toBe(502);
  });
});
