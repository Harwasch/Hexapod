import assert from "node:assert/strict";
import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { test } from "node:test";
import { build, loadConfigFromFile } from "vite";
import { draft, legalPages, render } from "./legal.mjs";

const web = resolve(import.meta.dirname, "..");
const pages = ["privacy", "terms", "cookies", "subprocessors", "dpa", "acceptable-use", "security"];
const read = (file) => readFileSync(file, "utf8");
const approved = {
  ...Object.fromEntries(Object.keys(draft.fields).map((name) => [name, "Reviewed & agreed"])),
  "SECURITY EMAIL": "reports@example.com",
  "SECURITY EXPIRY": "2099-08-01",
  "EFFECTIVE DATE": "2027-01-01",
};
const env = { LEGAL_LIVE: "true", LEGAL_APPROVAL: JSON.stringify(approved), LEGAL_VERSION: "v2" };

test("off and other sites never read approvals", () => {
  for (const value of [undefined, "", "false", "1", "TRUE"]) {
    assert.equal(legalPages({ LEGAL_LIVE: value, LEGAL_APPROVAL: "invalid" }, null, false), false);
  }
  assert.equal(legalPages(env, "globe", false), false);
  assert.equal(legalPages(env, null, true), false);
});

test("live requires approval and a release version", () => {
  for (const patch of [
    { LEGAL_APPROVAL: undefined },
    { LEGAL_APPROVAL: "{" },
    { LEGAL_VERSION: "" },
    { LEGAL_VERSION: draft.version },
    { LEGAL_VERSION: "v2\nDraft" },
  ]) {
    assert.throws(() => legalPages({ ...env, ...patch }, "app", false));
  }
});

test("each blank blocks publication", () => {
  for (const name of Object.keys(approved)) {
    for (const value of [undefined, "  ", "[UNFILLED]", "one\nContact: two"]) {
      assert.throws(
        () =>
          legalPages(
            { ...env, LEGAL_APPROVAL: JSON.stringify({ ...approved, [name]: value }) },
            null,
            false,
          ),
        name,
      );
    }
  }
});

test("only a valid contact and real dates can ship", () => {
  for (const patch of [
    { "SECURITY EMAIL": "missing" },
    { "SECURITY EMAIL": "a@example.com?x" },
    { "SECURITY EXPIRY": "2020-01-01" },
    { "SECURITY EXPIRY": "2099-02-30" },
    { "EFFECTIVE DATE": "later" },
  ]) {
    assert.throws(() =>
      legalPages(
        { ...env, LEGAL_APPROVAL: JSON.stringify({ ...approved, ...patch }) },
        "app",
        false,
      ),
    );
  }
});

test("drafts are complete, dated, script-free and have no assumed contact", () => {
  const files = render();
  for (const name of pages) {
    const html = files[name + "/index.html"];
    for (const text of [
      "Draft",
      draft.version,
      draft.date,
      "<h1",
      "<h2",
      'lang="en"',
      'name="viewport"',
    ])
      assert.ok(html.includes(text), name + " " + text);
    assert.doesNotMatch(html, /<script|\son\w+=|javascript:/i);
  }
  const txt = files[".well-known/security.txt"];
  for (const text of [
    "Draft",
    draft.version,
    draft.date,
    "Contact: mailto:[SECURITY EMAIL]",
    "Expires: [SECURITY EXPIRY]",
  ])
    assert.ok(txt.includes(text));
  for (const name of Object.keys(approved))
    assert.ok(
      Object.values(files)
        .join("")
        .includes("[" + name + "]"),
      name,
    );
  assert.match(files["terms/index.html"], /href="\/licences.txt"/);
});

// Run Vite's actual public-file copy and asset emission on one tiny entry.
test("app build replaces placeholders only on approval and clears them again on rollback", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "legal-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const page of ["privacy", "terms"])
    cpSync(join(web, "public", page), join(root, "public", page), { recursive: true });
  writeFileSync(join(root, "index.html"), "<!doctype html><title>Example</title>");
  const dist = join(root, "dist");
  const config = read(join(web, "vite.config.ts"));
  assert.ok(config.includes("legalPages(process.env, site, embedded)"));
  const { config: settings } = await loadConfigFromFile(
    { command: "build", mode: "production" },
    join(web, "vite.config.ts"),
  );
  const run = (values) =>
    build({
      root,
      configFile: false,
      envDir: false,
      logLevel: "silent",
      plugins: [legalPages(values, "app", false)],
      build: { license: settings.build.license },
    });
  await run(env);
  for (const name of pages) {
    const html = read(join(dist, name, "index.html"));
    assert.ok(html.includes("v2") && html.includes("2027-01-01"));
    assert.doesNotMatch(html, /Draft|Coming soon|\[[A-Z ]+\]|<script/i);
    assert.match(html, /Reviewed &amp; agreed/);
  }
  assert.match(
    read(join(dist, ".well-known/security.txt")),
    /^# .*v2.*2027-01-01\nContact: mailto:reports@example.com\nExpires: 2099-08-01T00:00:00Z\n$/,
  );
  if (settings.build.license) assert.ok(existsSync(join(dist, "licences.txt")));
  await run({});
  for (const name of pages) {
    const output = join(dist, name, "index.html");
    if (["terms", "privacy"].includes(name))
      assert.equal(read(output), read(join(web, "public", name, "index.html")));
    else assert.ok(!existsSync(output));
  }
  for (const path of [".well-known/security.txt", "legal.css"])
    assert.ok(!existsSync(join(dist, path)));
});
