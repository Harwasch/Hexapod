import type { Access } from "./access";

/** Once the camera was refused: is this a browser inside another app, opened from a link in a
 * post or a chat, where asking again can't help? iPhone apps that weren't built for it give
 * their pages no camera at all; Android ones carry "; wv" in their name and refuse without
 * asking anyone. The page then offers its link for a real browser. */
export function cameraless(
  nav: { userAgent: string; mediaDevices?: Partial<MediaDevices> | undefined } = navigator,
): boolean {
  return !nav.mediaDevices?.getUserMedia || nav.userAgent.includes("; wv)");
}

/** This scan's address, with its key if the page came with one: it left the address bar. */
export function linkOf({ placeId, key }: Access, origin = location.origin): string {
  if (!placeId) return origin + "/scan";
  const id = encodeURIComponent(placeId);
  return `${origin}/scan#${id}${key ? "/" + encodeURIComponent(key) : ""}`;
}
