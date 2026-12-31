// /request, a Cloudflare Pages function: hands what someone wants scanned to our own API, where it
// joins the scan requests in the data console. The API keeps the bounds that matter (a rate limit, a
// day's cap, its own checks), so this only makes sure the answers are whole and puts them in words.
const API = "https://twin-api.fly.dev/api/v1/scan-requests";
const FIELDS = { where: 20, kind: 40, size: 40, place: 200, name: 200, email: 254 };

const answer = (status, body = {}) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });

export async function onRequestPost({ request }) {
  if (request.headers.get("Origin") !== new URL(request.url).origin)
    return answer(403, { error: "forbidden" });
  const asked = (await request.json().catch(() => null)) ?? {};
  const said = {};
  for (const [name, most] of Object.entries(FIELDS)) {
    const text = typeof asked[name] === "string" ? asked[name].trim() : "";
    if (!text || text.length > most) return answer(400, { error: name });
    said[name] = text;
  }
  const sent = await fetch(API, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: said.name,
      email: said.email,
      notes: `Drone scan\n${said.where}: ${said.kind}, ${said.size}\n${said.place}`,
      website: typeof asked.website === "string" ? asked.website.slice(0, 500) : "",
    }),
  }).catch(() => null);
  if (sent?.ok) {
    const { video } = await sent.json().catch(() => ({}));
    return answer(202, { status: "received", video });
  }
  console.error("The API refused a scan request", sent?.status);
  // 422: its check of the address is stricter than a browser's.
  return sent?.status === 422 ? answer(400, { error: "email" }) : answer(502, { error: "busy" });
}
