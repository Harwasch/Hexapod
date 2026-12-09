/** Dev/preview rewrites for the lab pages; production Pages serves the directory indexes. */
export function labEntry(url: string): string | null {
  const [path, query] = url.split("?", 2);
  if (!path || !/^\/lab\/(?:hillside|robot-eye)\/?$/.test(path)) return null;
  return `${path.replace(/\/$/, "")}/index.html${query === undefined ? "" : `?${query}`}`;
}
