// What the page asks of our own API. It asks from the browser, not through a function beside the site:
// the API limits how often one address may ask, and through a function every visitor would share one.
const API = "https://twin-api.fly.dev/api/v1/scan-requests";
const FIELDS = { where: 20, kind: 40, size: 40, place: 200, name: 200, email: 254 };
/** The API's own limit on a video, said before anything is sent. */
export const MOST = 1_000_000_000;

const failed = (what, status) => Object.assign(new Error(`${what}: ${status}`), { status });
const post = async (what, url, body) => {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const { code } = await r.json().catch(() => ({}));
    throw Object.assign(failed(what, r.status), { code });
  }
  return r.json();
};

/** Sends what someone wants scanned. Resolves to the token of the private link for their video. */
export async function request(asked) {
  const said = {};
  for (const [name, most] of Object.entries(FIELDS)) {
    said[name] = (asked[name] ?? "").trim();
    // As the API says it: an answer that will not do.
    if (!said[name] || said[name].length > most) throw failed(name, 422);
  }
  const { video } = await post("request", API, {
    name: said.name,
    email: said.email,
    notes: `Drone scan\n${said.where}: ${said.kind}, ${said.size}`,
    address: said.place, // refused with the code "address" when it isn't in the United States
    website: asked.website ?? "", // a field only bots see and fill in
  });
  return video;
}

const STEPS = { start: "", finish: "/finish", status: "/status" };
/** The private link's page, and the computer waiting for it: "start", "finish" or "status". */
export async function videoLink(step, asked) {
  if (step === "start" && asked.size > MOST) throw failed(step, 413);
  try {
    return await post(step, `${API}/video${STEPS[step]}`, asked);
  } catch (e) {
    // A token that isn't one is no link either.
    if (e.status === 422 && step !== "finish") e.status = 404;
    throw e;
  }
}
