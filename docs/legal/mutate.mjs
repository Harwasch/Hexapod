// Run from the repository root. Each replacement lives only in a fresh scratch copy.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  appendFileSync,
  cpSync,
  mkdtempSync,
  readFileSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { join, resolve } from "node:path";

const piece = process.env.PIECE;
assert.ok(piece, "Set PIECE to a private scratch directory");
const cwd = mkdtempSync(join(piece, "legal-removals-"));
const test = "apps/web/scripts/legal.test.mjs";
const table = join(piece, "legal-removals.tsv");
const read = (path) => readFileSync(path, "utf8");
const rules = read("docs/legal/rules.jsonl")
  .trim()
  .split("\n")
  .map((line) => JSON.parse(line));
for (const path of [
  "docs/legal",
  test,
  "apps/web/scripts/legal.mjs",
  "apps/web/vite.config.ts",
  "apps/web/src/sites.ts",
  "apps/web/package.json",
  "apps/web/public/terms",
  "apps/web/public/privacy",
]) {
  cpSync(path, join(cwd, path), { recursive: true });
}
symlinkSync(resolve("apps/web/node_modules"), join(cwd, "apps/web/node_modules"), "dir");
function run(pattern) {
  const result = spawnSync(
    process.execPath,
    ["--test", "--test-reporter=tap", "--test-name-pattern=" + pattern, test],
    { cwd, encoding: "utf8" },
  );
  assert.ifError(result.error);
  return result;
}
const baseline = run(".");
assert.equal(baseline.status, 0, baseline.stdout + baseline.stderr);
writeFileSync(table, "ID\tRule\tResult\tTest\n");
let failed = 0;
for (const rule of rules) {
  const path = join(cwd, rule.path);
  const original = read(path);
  assert.equal(original.split(rule.old).length, 2, rule.id);
  writeFileSync(
    path,
    original.replace(rule.old, () => rule.new),
  );
  const result = run("^" + rule.test);
  writeFileSync(path, original);
  const caught = result.status === 1 && result.stdout.includes("not ok 1 - " + rule.test);
  if (!caught) {
    failed++;
    writeFileSync(join(cwd, rule.id + ".log"), result.stdout + result.stderr);
  }
  appendFileSync(
    table,
    [rule.id, rule.rule, caught ? "caught" : "check", rule.test].join("\t") + "\n",
  );
}
assert.equal(failed, 0, "Review logs in " + cwd);
console.info(rules.length + " removals caught");
