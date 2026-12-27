import { describe, expect, it, vi } from "vitest";

import { check, placeFrom, send, type Report } from "./form";

const report: Report = { place: "p1", reason: "My house is in it", email: "", website: "" };

describe("report form", () => {
  it("takes the place from the link, and nothing that is not an id", () => {
    expect(placeFrom("?place=6b167207-8b3f-4a16")).toBe("6b167207-8b3f-4a16");
    expect(placeFrom("?place=%3Cimg%3E")).toBe("");
    expect(placeFrom("")).toBe("");
  });

  it("needs a reason, and a real email only when one is given", () => {
    expect(check(report)).toBeNull();
    expect(check({ ...report, email: "ada@example.com" })).toBeNull();
    expect(check({ ...report, reason: " \n" })?.field).toBe("reason");
    expect(check({ ...report, email: "ada@" })?.field).toBe("email");
  });

  it("sends the report to our API, with no email as null", async () => {
    const fetchImpl = vi.fn((_url: string, _init: RequestInit) =>
      Promise.resolve(new Response("{}", { status: 202 })),
    );
    expect(await send(report, { base: "https://api.test", fetchImpl })).toBeNull();
    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(url).toBe("https://api.test/api/v1/reports");
    expect(JSON.parse(init.body as string)).toEqual({ ...report, email: null });
  });

  it.each([
    [429, "in a minute"],
    [422, "Check the form"],
    [503, "later"],
    [500, "later"],
  ])("says what to do after a %i", async (status, words) => {
    const fetchImpl = () => Promise.resolve(new Response("{}", { status }));
    expect(await send(report, { fetchImpl })).toContain(words);
  });

  it("says so when the server cannot be reached", async () => {
    const fetchImpl = () => Promise.reject(new TypeError("offline"));
    expect(await send(report, { fetchImpl })).toContain("connection");
  });
});
