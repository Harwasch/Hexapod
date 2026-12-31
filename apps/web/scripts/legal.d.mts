import type { Plugin } from "vite";

export function legalPages(
  env: NodeJS.ProcessEnv,
  site: "app" | "globe" | null,
  embedded: boolean,
): Plugin | false;
