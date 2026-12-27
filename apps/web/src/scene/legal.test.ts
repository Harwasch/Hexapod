import { expect, test } from "vitest";
import { legalLinks } from "./legal";

test("the web app's own pages by default, the ones the iPhone app opens", () => {
  const links = legalLinks("p1", {});
  expect(links.map((l) => l.label)).toEqual(["Report", "Privacy", "Terms"]);
  expect(new URL(links[0]!.href).pathname).toBe("/report");
  expect(new URL(links[0]!.href).searchParams.get("place")).toBe("p1");
  expect(links.slice(1).map((l) => l.href)).toEqual(["/privacy", "/terms"]);
});

test("a build can point them elsewhere", () => {
  const links = legalLinks(undefined, { VITE_PRIVACY_URL: "https://example.com/privacy" });
  expect(links[1]?.href).toBe("https://example.com/privacy");
});
