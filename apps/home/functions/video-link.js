// /video-link, a Cloudflare Pages function: the private link's page and the computer waiting for it
// ask our API here, so neither needs to know its address. The video itself never passes through: it
// goes straight to storage, at the addresses "start" gives.
const API = "https://twin-api.fly.dev/api/v1/scan-requests/video";
const STEPS = { start: "", finish: "/finish", status: "/status" };
// The API's own limit. Said here as a 413, which the page can explain.
export const MOST = 1_000_000_000;

const answer = (status, body = {}) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });

export async function onRequestPost({ request }) {
  if (request.headers.get("Origin") !== new URL(request.url).origin)
    return answer(403, { error: "forbidden" });
  const { step, ...asked } = (await request.json().catch(() => null)) ?? {};
  if (!Object.hasOwn(STEPS, step)) return answer(400, { error: "step" });
  if (step === "start" && asked.size > MOST) return answer(413, { error: "size" });
  const sent = await fetch(API + STEPS[step], {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(asked),
  }).catch(() => null);
  if (sent?.ok) return answer(200, await sent.json());
  if (sent && sent.status !== 404 && sent.status !== 410)
    console.error("The API refused a video", step, sent.status);
  // A token that isn't one is no link either.
  if (sent?.status === 422 && step !== "finish") return answer(404, { error: "link" });
  return answer(sent && sent.status < 500 ? sent.status : 502, { error: "video" });
}
