const key = "account-return";
const lifetime = 10 * 60_000;
const place = /^#[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const invitation = /^[A-Za-z0-9_-]{43}$/;
interface Receipt {
  kind: string | undefined;
  token: string;
}
let current: () => Receipt | null = () => null;

let onChallenge: (() => void) | undefined;
export function checkedChallenge(required: boolean) {
  const resume = onChallenge;
  onChallenge = undefined;
  if (required) resume?.();
}

export function clearTrip() {
  onChallenge = undefined;
  try {
    sessionStorage.removeItem(key);
  } catch {
    // The browser can disable tab storage.
  }
}

// Keep the destination in this tab only once the provider is ready to open.
export function googleTrip(callback: URL) {
  const receipt = current();
  const token = receipt?.kind === "invite" ? receipt.token : "";
  const scene = place.test(location.hash) ? location.hash : "";
  if (!token && !scene) return;
  const id = crypto.randomUUID();
  callback.hash = "";
  callback.searchParams.set(key, id);
  return () => {
    if (receipt !== current()) return;
    sessionStorage.setItem(
      key,
      JSON.stringify({ id, token, scene, expires: Date.now() + lifetime }),
    );
    window.setTimeout(clearTrip, lifetime);
  };
}

export function resumeTrip(read: typeof current, receive: (token: string) => void) {
  current = read;
  const url = new URL(location.href);
  const id = url.searchParams.get(key);
  if (id !== null) {
    url.searchParams.delete(key);
    history.replaceState(history.state, "", url);
  }
  try {
    const raw = sessionStorage.getItem(key);
    clearTrip();
    if (!raw || url.hash) return;
    const { id: expected, token, scene, expires } = JSON.parse(raw) as Record<string, unknown>;
    if (typeof expires !== "number" || expires <= Date.now() || expires > Date.now() + lifetime)
      return;
    const restore = () => {
      if (current() || location.hash || expires <= Date.now()) return;
      if (typeof token === "string" && invitation.test(token)) receive(token);
      else if (typeof scene === "string" && place.test(scene)) {
        url.hash = scene;
        history.replaceState(history.state, "", url);
        window.dispatchEvent(new Event("hashchange"));
      }
    };
    if (id && expected === id) return restore();
    // A two-step callback lands on the bare scene page. Wait for the existing
    // server challenge check before opening anything there.
    if (
      import.meta.env.VITE_AUTH_SELF_HOSTED === "true" &&
      id === null &&
      url.pathname === "/scene.html" &&
      !url.search
    ) {
      onChallenge = restore;
      window.setTimeout(() => checkedChallenge(false), expires - Date.now());
    }
  } catch {
    // A missing or unreadable receipt leaves normal sign-in available.
  }
}
