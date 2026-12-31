// The page behind the private link: the phone's own camera takes a video of the space, and it goes
// straight to our private storage, in parts so a dropped connection costs one part and not the lot.
import { parts, send } from "./sending.js";

const $ = (id) => document.getElementById(id);
const token = location.hash.slice(1);
let video = null; // what they filmed, kept until it has arrived
let awake = null;

const ask = async (step, more) => {
  const r = await fetch("/video-link", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, step, ...more }),
  });
  if (!r.ok) throw Object.assign(new Error(`${step}: ${r.status}`), { status: r.status });
  return r.json();
};

// "ask" to film, "going", "stuck" on the way, "done", or "gone": no such link
const face = (at, wrong = "") => {
  $("film").dataset.at = at;
  $("take").hidden = at !== "ask";
  $("going").hidden = at !== "going";
  $("tick").toggleAttribute("hidden", at !== "done"); // a drawing has no .hidden of its own
  $("again").hidden = at !== "stuck";
  $("shot").hidden = !video || at === "ask";
  $("stage").hidden = at === "gone";
  $("kept").hidden = at === "gone";
  $("say").textContent = {
    ask: "Show us your space",
    going: "Sending",
    stuck: "Not sent yet",
    done: "Thank you",
    gone: "This link has ended",
  }[at];
  $("tell").textContent = {
    ask: "Walk through it for about a minute.",
    going: "Keep this page open.",
    stuck: "Your video is still here.",
    done: "We have your video.",
    gone: "",
  }[at];
  $("wrong").textContent = wrong;
};
const far = (part) => {
  const n = Math.round(part * 100);
  $("ring").style.strokeDasharray = `${n} 100`;
  $("percent").textContent = `${n}%`;
  $("going").setAttribute("aria-valuenow", n);
};

const go = async () => {
  face("going");
  far(0);
  awake = await navigator.wakeLock?.request("screen").catch(() => null);
  try {
    const started = await ask("start", { type: video.type || "video/mp4", size: video.size });
    const sent = await send(parts(video, started), far);
    await ask("finish", { parts: sent });
    face("done");
  } catch (e) {
    console.warn(e);
    if (e.status === 404 || e.status === 410) face("gone");
    else if (e.status === 409) face("done");
    else if (e.status === 413) {
      video = null;
      face("ask", "That video is too long. Please take a shorter one.");
    } else face("stuck", "The connection dropped.");
  } finally {
    void awake?.release();
  }
};

$("file").onchange = () => {
  video = $("file").files[0] ?? null;
  $("file").value = "";
  if (!video) return;
  $("shot").src = URL.createObjectURL(video);
  void $("shot")
    .play()
    .catch(() => undefined);
  void go();
};
$("again").onclick = go;
addEventListener("beforeunload", (e) => {
  if ($("film").dataset.at === "going") e.preventDefault();
});

face(token ? "ask" : "gone");
if (token)
  ask("status")
    .then(({ received }) => received && !video && face("done"))
    .catch((e) => (e.status === 404 || e.status === 410) && face("gone"));
