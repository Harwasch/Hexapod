/**
 * Which pages each website carries. One code base, two sites on one Pages project:
 *
 * - `app`, https://twin-web-f57.pages.dev: places, their Scan and Simulator views, scanning
 *   from a browser (`scan`, and `camera`, its earlier address), the report form and the legal pages. Its root is the list of places.
 * - `globe`, https://globe.twin-web-f57.pages.dev (the Pages branch `globe`): the earlier globe,
 *   its scan gallery, phone upload page, data console, Worlds and landing page.
 *
 * `WEB_SITE` picks one at build time. Unset (dev, e2e, CI) builds every page together, with
 * the globe at the root.
 *
 * Nothing in the app links to the globe. Addresses that were handed out before the split still
 * work: the iPhone app shares `/view.html#<site>` and the API's QR codes open
 * `/upload.html#<token>`, so the app redirects those to the globe site (browsers carry the
 * fragment across a redirect).
 */
export const SITE_ORIGINS = {
  app: "https://twin-web-f57.pages.dev",
  globe: "https://globe.twin-web-f57.pages.dev",
} as const;

export type Site = keyof typeof SITE_ORIGINS;

export const SITE_PAGES: Record<Site, readonly string[]> = {
  // globe-embed is the iPhone app's own globe component, not a page anyone browses to. It
  // stays here because installed builds load it from this origin and refuse any other
  // (apps/ios/Modules/Globe/Sources/Globe/GlobeOrigin.swift).
  app: ["scene", "scan", "camera", "report", "globe-embed"],
  globe: ["index", "view", "upload", "admin", "worlds", "landing", "finder"],
};

export function siteFrom(value: string | undefined): Site | null {
  if (!value) return null;
  if (value === "app" || value === "globe") return value;
  throw new Error(`WEB_SITE must be "app" or "globe", not "${value}"`);
}

/** The site's Pages `_redirects`: each page that lives on the other site, by both its names. */
export function redirects(site: Site): string {
  const other: Site = site === "app" ? "globe" : "app";
  // The globe's workspace sign-in comes back to an address with no file of its own
  // (features/land/identity.ts). With a 404.html, Pages no longer answers it with the root.
  const own = site === "globe" ? "/auth/land/callback / 200\n" : "";
  const moved = SITE_PAGES[other]
    .filter((page) => page !== "index" && page !== "globe-embed")
    .flatMap((page) =>
      [`/${page}`, `/${page}.html`].map((from) => `${from} ${SITE_ORIGINS[other]}/${page} 302\n`),
    )
    .join("");
  return own + moved;
}
