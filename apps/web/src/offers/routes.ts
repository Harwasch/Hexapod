/** Exact document rewrites for Vite; production Pages serves these directory indexes. */
export function offerEntry(url: string): string | null {
  const [path, query] = url.split("?", 2);
  if (!path || !/^\/offers(?:\/(?:restoration|zone-0))?\/?$/.test(path)) return null;
  return `${path.replace(/\/$/, "")}/index.html${query === undefined ? "" : `?${query}`}`;
}
