import { afterEach, describe, expect, it, vi } from "vitest";
import { MOST, onRequestPost } from "../functions/video-link.js";
import { parts, send } from "./sending.js";

afterEach(() => vi.unstubAllGlobals());

describe("sending a video in parts", () => {
  const video = new Blob(["abcdefgh"]);
  const cut = parts(video, { size: 3, urls: ["/1", "/2", "/3"] });

  it("cuts it where the server said, and keeps the answers in order", async () => {
    expect(await Promise.all(cut.map((p) => p.body.text()))).toEqual(["abc", "def", "gh"]);
    const heard = [];
    const sender = async (url) => {
      await new Promise((ok) => setTimeout(ok, url === "/1" ? 20 : 1));
      return `"${url}"`;
    };
    expect(await send(cut, (n) => heard.push(n), { sender })).toEqual(['"/1"', '"/2"', '"/3"']);
    expect(heard.at(-1)).toBe(1);
  });

  it("tries a part again, and gives up after four", async () => {
    let left = 3;
    const shaky = async (url) => {
      if (url === "/2" && left-- > 0) throw new Error("no connection");
      return url;
    };
    expect(await send(cut, () => undefined, { sender: shaky, rest: 0 })).toEqual([
      "/1",
      "/2",
      "/3",
    ]);
    const dead = vi.fn(async () => {
      throw new Error("no connection");
    });
    await expect(
      send(cut.slice(0, 1), () => undefined, { sender: dead, rest: 0 }),
    ).rejects.toThrow();
    expect(dead).toHaveBeenCalledTimes(4);
  });
});

describe("the private link", () => {
  const ask = (body, origin = "https://home.example") =>
    onRequestPost({
      request: new Request("https://home.example/video-link", {
        method: "POST",
        headers: { Origin: origin },
        body: JSON.stringify(body),
      }),
    });
  const api = (status, body = {}) => {
    const f = vi.fn(async () => Response.json(body, { status }));
    vi.stubGlobal("fetch", f);
    return f;
  };

  it("asks only the three things it may, of our API", async () => {
    const f = api(200, { received: true });
    const r = await ask({ step: "status", token: "t" });
    expect(await r.json()).toEqual({ received: true });
    expect(f.mock.calls[0][0]).toBe("https://twin-api.fly.dev/api/v1/scan-requests/video/status");
    expect(f.mock.calls[0][1].body).toBe('{"token":"t"}');
    f.mockClear();
    expect((await ask({ step: "toString", token: "t" })).status).toBe(400);
    expect((await ask({ step: "start", token: "t", size: MOST + 1 })).status).toBe(413);
    expect((await ask({ step: "status", token: "t" }, "https://other.example")).status).toBe(403);
    expect(f).not.toHaveBeenCalled();
  });

  it("tells a link that has ended from a server in trouble", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    for (const [from, to] of [
      [404, 404],
      [410, 410],
      [422, 404],
      [409, 409],
      [500, 502],
    ]) {
      api(from);
      expect((await ask({ step: "start", token: "t", size: 1 })).status).toBe(to);
    }
    api(422);
    expect((await ask({ step: "finish", token: "t" })).status).toBe(422);
  });
});
