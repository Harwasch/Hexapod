/** The two websites built from this one package (`sites.ts`). */
import { existsSync } from "node:fs";
import { resolve } from "node:path";

import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ProductHeader } from "@/shared/ProductHeader";

import { redirects, SITE_PAGES, siteFrom } from "../sites";

describe("the app and the globe sites", () => {
  it("share no page, and every page exists", () => {
    const pages = [...SITE_PAGES.app, ...SITE_PAGES.globe];
    expect(new Set(pages).size).toBe(pages.length);
    for (const page of pages)
      expect(existsSync(resolve(__dirname, `../../${page}.html`)), page).toBe(true);
  });

  it("send links handed out before the split to where the page is now", () => {
    const lines = redirects("app").split("\n");
    // What the iPhone app shares, and what the API's upload QR code opens.
    expect(lines).toContain("/view.html https://globe.twin-web-f57.pages.dev/view 302");
    expect(lines).toContain("/upload.html https://globe.twin-web-f57.pages.dev/upload 302");
    expect(redirects("globe")).toContain("/auth/land/callback / 200\n");
    expect(redirects("app")).not.toContain("/auth/");
    expect(redirects("globe")).toContain("/scene.html https://twin-web-f57.pages.dev/scene 302\n");
  });

  it("never redirect the root, or a page the site has", () => {
    for (const site of ["app", "globe"] as const) {
      const sources = redirects(site)
        .split("\n")
        .map((line) => line.split(" ")[0]);
      expect(sources).not.toContain("/");
      for (const page of SITE_PAGES[site]) expect(sources).not.toContain(`/${page}`);
    }
    expect(redirects("globe")).not.toContain("globe-embed");
  });

  it("refuse a site that does not exist", () => {
    expect(siteFrom(undefined)).toBeNull();
    expect(() => siteFrom("main")).toThrow("WEB_SITE");
  });

  it("give places a header with no links to the globe", () => {
    const { container } = render(<ProductHeader />);
    const links = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(links).toEqual(["scene.html"]);
  });
});
