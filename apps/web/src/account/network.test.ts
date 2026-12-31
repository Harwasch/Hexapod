import { expect, it } from "vitest";

it("keeps unit test fetches on loopback", async () => {
  expect(globalThis.fetch.name).toBe("loopbackFetch");
  for (const url of ["https://example.com", "http://192.0.2.1", "http://[2001:db8::1]"]) {
    await expect(fetch(url)).rejects.toThrow(/outside network/);
  }
});
