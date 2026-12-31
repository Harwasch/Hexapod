import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "node:test";
import { render } from "../../apps/web/scripts/legal.mjs";

const root = resolve(import.meta.dirname, "../..");
const read = (path) => readFileSync(resolve(root, path), "utf8");
const sources = read("docs/legal/SOURCES.md");
const rows = sources.split("\n").filter((line) => line.startsWith("- `"));
const references = (line) => Array.from(line.matchAll(/`([^`]+)`/g), (m) => m[1]);

test("each paragraph and all its sentences have a source entry", () => {
  const expected = ["shared#header", "shared#footer", "security.txt#fields"];
  for (const [path, html] of Object.entries(render())) {
    if (!path.endsWith(".html")) continue;
    const body = html.split("</main>")[0];
    for (const match of body.matchAll(/<p id="([^"]+)">([\s\S]+?)<\/p>/g)) {
      const sentences = match[2]
        .replace(/<code>[^<]+<\/code>/g, "key")
        .replace(/<[^>]+>/g, "")
        .trim()
        .split(/(?<=[.!?])\s+/);
      expected.push(path.split("/")[0] + "#" + match[1] + " (" + sentences.length + ")");
    }
    assert.doesNotMatch(
      body.replace(/<p id="[^"]+">[\s\S]*?<\/p>|<h[12]>[^<]+<\/h[12]>/g, "").split("<main>")[1],
      /\S/,
    );
  }
  assert.deepEqual(rows.map((row) => references(row)[0]).sort(), expected.sort());
});

// Read a sibling tree only until its implementation is present in this checkout.
const siblings = {
  rights: ["codex/feat-data-rights", "apps/api/app/services/consents.py"],
  auth: ["codex/feat-auth-service", "apps/auth/options.mjs"],
  billing: ["codex/feat-billing", "apps/api/app/services/stripe.py"],
  ops: ["codex/feat-ops-security", "infra/ops/archive-lifecycle.json"],
  launch: ["origin/claude/fix-launch-gaps", "apps/web/public/404.html"],
};
const cache = new Map();
function check(ref) {
  const match = /^(?:(\w+)@)?([\w.[\]/-]+):(\d+)#(.+)$/.exec(ref);
  assert.ok(match, ref);
  const [, piece, path, line, symbol] = match;
  const key = piece + "@" + path;
  if (!cache.has(key)) {
    const sibling = piece && siblings[piece];
    assert.ok(!piece || sibling, ref);
    const separate = sibling && !existsSync(resolve(root, sibling[1]));
    const file = separate
      ? execFileSync("git", ["show", sibling[0] + ":" + path], { cwd: root, encoding: "utf8" })
      : read(path);
    cache.set(key, file.split("\n"));
  }
  const lines = cache.get(key);
  assert.ok(
    lines[Number(line) - 1]?.includes(symbol) || lines.some((s) => s.includes(symbol)),
    ref,
  );
}
test("each source file and symbol exists", () => {
  assert.ok(rows.length);
  for (const row of rows) {
    const [, ...refs] = references(row);
    assert.ok(refs.length, row);
    refs.forEach(check);
  }
});
