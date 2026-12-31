/// <reference types="vite/client" />
/** Preserve phone pairing and preferences across the staff sign-in cutover. */
export const staffLogin = import.meta.env.VITE_STAFF_LOGIN === "true";

function clean(storage: Storage) {
  storage.removeItem("hexapod.worlds.session-token");
  const key = "twin.settings.v1";
  const saved = storage.getItem(key);
  if (!saved) return;
  try {
    const data = JSON.parse(saved) as { state?: { writeToken?: string } };
    if (data.state?.writeToken && !data.state.writeToken.startsWith("hex_browser_")) {
      delete data.state.writeToken;
      storage.setItem(key, JSON.stringify(data));
    }
  } catch {
    storage.removeItem(key);
  }
}

if (staffLogin) {
  for (const name of ["localStorage", "sessionStorage"] as const) {
    try {
      clean(window[name]);
    } catch {
      // Storage disabled for this origin.
    }
  }
}
