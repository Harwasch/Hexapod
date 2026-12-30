/**
 * Report and policy links in every place menu and the account menu, including shared places
 * and visitor scans. They open the web app's /report, /privacy and /terms pages, the same ones the iPhone
 * app opens; a build may point them elsewhere with VITE_REPORT_URL, VITE_PRIVACY_URL and
 * VITE_TERMS_URL (public values).
 */
export interface LegalLink {
  label: string;
  href: string;
}
const env = import.meta.env as Record<string, string | undefined>;

export function legalLinks(place?: string, source = env): LegalLink[] {
  // An empty override falls back to our own page, as an unset one does.
  const pick = (key: string, path: string) => {
    const value = source[key]?.trim();
    return value?.length ? value : path;
  };
  const report = new URL(pick("VITE_REPORT_URL", "/report"), location.href);
  if (place) report.searchParams.set("place", place);
  return [
    { label: "Report", href: report.toString() },
    { label: "Privacy", href: pick("VITE_PRIVACY_URL", "/privacy") },
    { label: "Terms", href: pick("VITE_TERMS_URL", "/terms") },
  ];
}
