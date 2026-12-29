/** The public home page (apps/home), a site of its own. `VITE_HOME_URL` points elsewhere. */
const given = (import.meta.env as Record<string, string | undefined>).VITE_HOME_URL?.trim();
export const HOME = given?.length ? given : "https://home.twin-web-f57.pages.dev/";
