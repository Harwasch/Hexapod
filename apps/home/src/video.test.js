import { describe, expect, it, vi } from "vitest";
import { parts, send } from "./sending.js";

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
