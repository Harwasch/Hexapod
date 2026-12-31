import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const source = (file) =>
  readFileSync(resolve(import.meta.dirname, "../../../docs/legal", file), "utf8");
export const draft = JSON.parse(source("release.json"));
const titles = {
  privacy: "Privacy",
  terms: "Terms",
  cookies: "Cookies",
  subprocessors: "Subprocessors",
  dpa: "Data Processing Addendum",
  "acceptable-use": "Acceptable Use",
  security: "Security",
};

function escape(text) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

// The review copy is only returned in memory. The build always supplies an approval.
export function render(version = draft.version, fields = null) {
  const date = fields ? fields["EFFECTIVE DATE"] : draft.date;
  const label = (fields ? "" : "Draft · ") + "Version " + version + " · " + date;
  const files = { "legal.css": source("legal.css") };
  for (const [slug, title] of Object.entries(titles)) {
    const links = Object.entries(titles)
      .map(
        ([path, name]) =>
          `<a href="/${path}"${slug === path ? ' aria-current="page"' : ""}>${name}</a>`,
      )
      .join(" ");
    const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>${title} · Teloverse</title>
<link rel="stylesheet" href="/legal.css">
</head>
<body>
<header><strong>Teloverse</strong><span>${label}</span></header>
<main><h1>${title}</h1>
${source(slug + ".html").replace(/\[[A-Z\s]+\]/g, (key) => key.replace(/\s+/g, " "))}
</main>
<footer>
<nav aria-label="Legal">${links}</nav>
<p>[COMPANY LEGAL NAME] · [COMPANY ADDRESS]<br>[CONTACT] · Effective [EFFECTIVE DATE]</p>
</footer>
</body></html>`;
    files[slug + "/index.html"] = fields
      ? html.replace(/\[([^\]]+)\]/g, (_, key) => escape(fields[key]))
      : html;
  }
  files[".well-known/security.txt"] = `# Teloverse · ${label}
Contact: mailto:${fields ? fields["SECURITY EMAIL"] : "[SECURITY EMAIL]"}
Expires: ${fields ? fields["SECURITY EXPIRY"] : "[SECURITY EXPIRY]"}T00:00:00Z
`;
  return files;
}

function dateOnly(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && new Date(value).toISOString().startsWith(value);
}

export function candidate(env) {
  const version = env.LEGAL_VERSION ?? "";
  if (!/^[\w.-]{1,64}$/.test(version) || /draft/i.test(version))
    throw new Error("Set LEGAL_VERSION");
  let fields;
  try {
    fields = JSON.parse(env.LEGAL_APPROVAL ?? "{}");
  } catch {
    throw new Error("Invalid LEGAL_APPROVAL");
  }
  for (const name of Object.keys(draft.fields)) {
    const value = fields?.[name];
    if (typeof value !== "string" || !value.trim() || /[[\]\r\n]/.test(value))
      throw new Error("Fill " + name);
  }
  if (!/^[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$/.test(fields["SECURITY EMAIL"]))
    throw new Error("Check SECURITY EMAIL");
  if (
    !dateOnly(fields["EFFECTIVE DATE"]) ||
    !dateOnly(fields["SECURITY EXPIRY"]) ||
    Date.parse(fields["SECURITY EXPIRY"]) <= Date.now()
  )
    throw new Error("Check release dates");
  const files = render(version, fields);
  const review = createHash("sha256").update(JSON.stringify(files)).digest("hex");
  return { files, review };
}

/**
 * @param {NodeJS.ProcessEnv} env
 * @param {"app" | "globe" | null} site
 * @param {boolean} embedded
 * @returns {import("vite").Plugin | false}
 */
export function legalPages(env, site, embedded) {
  if (env.LEGAL_LIVE !== "true" || site === "globe" || embedded) return false;
  const { files, review } = candidate(env);
  if (env.LEGAL_REVIEW !== review) throw new Error("Check LEGAL_REVIEW against the approved pages");
  return {
    name: "approved-legal-pages",
    apply: "build",
    generateBundle() {
      for (const [fileName, source] of Object.entries(files))
        this.emitFile({ type: "asset", fileName, source });
    },
  };
}
