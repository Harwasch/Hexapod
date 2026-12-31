import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import pg from "pg";
import { move } from "../move.mjs";
import { migrate } from "../migrate.mjs";

const old = "https://old.example.com",
  next = "https://new.example.com";
const user = {
  id: "subject",
  email: "person@example.com",
  emailVerified: true,
  google: "google-subject",
};
const person = "person";
const hash = (s) => createHash("sha256").update(s).digest("hex");
const a = hash(old + "\0" + user.id),
  b = hash(next + "\0" + user.id);
const source = { id: person, principal_id: a };
const links = [a, b].map((principal_id) => ({
  principal_id,
  subject: user.id,
  person_id: person,
  hosted: principal_id === b,
  revoked: false,
}));
const snapshot = hash(JSON.stringify([a, b, person, user.email, true, user.google]));
const existing = { ...user, untouched: true };
function fixture({
  people = [source],
  aliases = links,
  history = [{ snapshot }],
  accounts = [existing],
  googleCount = 1,
  active = "",
  otherBindings = 0,
} = {}) {
  const statements = [];
  const query = async (sql, args) => {
    statements.push([sql, args]);
    if (sql.includes("FROM public.people")) return { rows: people };
    if (sql.startsWith("SELECT * FROM public.signin_links")) return { rows: aliases };
    if (sql.startsWith("SELECT * FROM auth.imported")) return { rows: history };
    if (sql.startsWith("SELECT email,")) return { rows: accounts };
    if (sql.includes("FROM auth.account"))
      return { rowCount: sql.includes("providerId") ? googleCount : 1 + otherBindings };
    if (active && sql.startsWith('SELECT FROM auth."' + active + '"')) return { rowCount: 1 };
    return { rows: [], rowCount: 0 };
  };
  return { query, statements };
}
const data = { old, next, users: [user] };
test("moves require explicit modes, secure independent issuers and unambiguous rows", async () => {
  const reject = async (input, mode = "dry-run") => {
    const db = fixture({ history: [], aliases: [] });
    await assert.rejects(move(db, input, mode));
    assert(!db.statements.some(([s]) => s === "COMMIT"));
    if (mode === "write" || input.old !== old || input.next !== next)
      assert.equal(db.statements.length, 0);
    if (input.users.length === 1 && Array.isArray(input.users))
      assert(!db.statements.some(([s]) => s.includes("FROM public.people")));
  };
  await reject(data, "write");
  for (const changes of [
    { next: old },
    { old: "https://old.example.com/path" },
    { next: "http://new.example.com" },
    { users: [] },
    {
      users: {
        length: 1,
        *[Symbol.iterator]() {
          yield user;
        },
      },
    },
    { users: [user, user] },
  ])
    await reject({ ...data, ...changes });
  for (const changes of [
    { id: "" },
    { id: "a\0b" },
    { id: ["first"] },
    { id: "a".repeat(513) },
    { google: "" },
    { emailVerified: 1 },
    { email: "invalid" },
    { email: "A@example.com" },
    { email: "a".repeat(320) + "@example.com" },
  ])
    await reject({ ...data, users: [{ ...user, ...changes }] });
});
test("moves preserve issuer, subject and person, refusing changes or an unsafe rollback", async () => {
  for (const overrides of [
    { people: [source, source] },
    { people: [{ ...source, principal_id: b }] },
    { people: [{ ...source, deleted_at: new Date() }] },
    ...[{ person_id: "other" }, { hosted: true }, { subject: "other" }, { revoked: true }].map(
      (row) => ({ aliases: [{ ...links[0], ...row }, links[1]] }),
    ),
    { aliases: links.slice(0, 1) },
    { history: [{ snapshot: "other" }] },
    { accounts: [{ ...existing, email: "other@example.com" }] },
    { accounts: [{ ...existing, emailVerified: false }] },
    { accounts: [{ ...existing, untouched: false }] },
    { googleCount: 0 },
    { otherBindings: 1 },
    ...["session", "passkey", "twoFactor", "scimUser"].map((active) => ({ active })),
  ]) {
    const db = fixture(overrides);
    await assert.rejects(move(db, data, "rollback"));
    assert.equal(db.statements.at(-1)[0], "ROLLBACK");
    assert(!db.statements.some(([s]) => s.startsWith("DELETE")));
  }
  for (const [mode, aliases] of [
    ["apply", [links[1]]],
    ["check", []],
    ["rollback", []],
  ])
    await assert.rejects(move(fixture({ history: [], aliases }), data, mode));
  for (const mode of ["dry-run", "check", "rollback", "apply"]) {
    const db = fixture();
    assert.equal(await move(db, data, mode), 1);
    assert.equal(db.statements[0][0], "BEGIN ISOLATION LEVEL SERIALIZABLE");
    assert.match(db.statements[1][0], /pg_advisory_xact_lock/);
    assert.equal(
      db.statements.at(-1)[0],
      ["apply", "rollback"].includes(mode) ? "COMMIT" : "ROLLBACK",
    );
    assert.equal(
      db.statements.some(([s]) => s.includes('DELETE FROM auth."user"')),
      mode === "rollback",
    );
  }
});
test("schema changes require the migration role, the auth schema and matching history", async (t) => {
  let who = { name: "signin_migrator", schema: "auth" },
    history = [];
  t.mock.method(pg.Client.prototype, "connect", async () => undefined);
  t.mock.method(pg.Client.prototype, "end", async () => undefined);
  let saved = [];
  t.mock.method(pg.Client.prototype, "query", async (sql, args) => {
    if (sql.includes("current_user")) return { rows: [who] };
    if (sql.startsWith("SELECT *")) return { rows: history };
    if (sql.startsWith("INSERT INTO auth.migrations"))
      saved.push({ name: args[0], checksum: args[1] });
    return { rows: [] };
  });
  const run = () => migrate("postgresql://invalid.example.com/unused");
  await assert.rejects(migrate(""));
  await run();
  assert(saved.length >= 5);
  const original = who;
  for (const changes of [{ name: "signin_runtime" }, { schema: "public" }]) {
    who = { ...original, ...changes };
    await assert.rejects(run(), /Wrong migration/);
  }
  who = original;
  for (const change of [{ name: "other" }, { checksum: "other" }]) {
    history = [{ ...saved[0], ...change }];
    await assert.rejects(run(), /history changed/);
  }
  history = [...saved, saved[0]];
  await assert.rejects(run(), /Missing migration/);
});

test("the importer must be switched on explicitly before accessing its input", async (t) => {
  const { runImport } = await import("../move.mjs");
  let reads = 0;
  const input = {
    async *[Symbol.asyncIterator]() {
      reads++;
      yield "{}";
    },
  };
  const connect = t.mock.method(pg.Client.prototype, "connect", async () => {
    throw Error("fixture");
  });
  const url = "postgresql://invalid.example.com/unused";
  for (const env of [
    {},
    { AUTH_MOVE_URL: url },
    { AUTH_MOVE_URL: url, AUTH_SELF_HOSTED: "false" },
    { AUTH_SELF_HOSTED: "true" },
  ]) {
    await assert.rejects(runImport(env, input));
  }
  assert.equal(reads, 0);
  assert.equal(connect.mock.callCount(), 0);
  await assert.rejects(
    runImport({ AUTH_SELF_HOSTED: "true", AUTH_MOVE_URL: url }, input),
    /fixture/,
  );
  assert.equal(reads, 1);
});
test("an earlier issuer link survives import and rollback", async () => {
  const db = fixture({ aliases: [links[0]], history: [] });
  await move(db, data, "apply");
  assert.equal(
    db.statements.filter(([q]) => q.startsWith("INSERT INTO public.signin_links")).length,
    1,
  );
  assert.deepEqual(db.statements.find(([q]) => q.startsWith("INSERT INTO auth.imported"))[1], [
    user.id,
    snapshot,
    true,
  ]);
  const back = fixture({ history: [{ snapshot, old_link: true }] });
  await move(back, data, "rollback");
  const [sql, args] = back.statements.find(([q]) =>
    q.startsWith("DELETE FROM public.signin_links"),
  );
  assert.match(sql, /principal_id=\$2 AND NOT \$3/);
  assert.deepEqual(args, [b, a, true]);
});
test("import identifies all refused rows without addresses and supports explicit exclusions", async () => {
  const pair = {
    ...data,
    users: [user, { ...user, id: "other", email: "other@example.com" }, { ...user, id: "" }],
  };
  await assert.rejects(
    move(fixture({ people: [] }), pair, "dry-run"),
    (e) =>
      e.message.includes("row 1: never opened") &&
      e.message.includes("row 2: never opened") &&
      e.message.includes("row 3: invalid") &&
      !e.message.includes("@"),
  );
  for (const [people, skip, reason] of [
    [[], "neverOpened", "never opened"],
    [[{ ...source, deleted_at: new Date() }], "deleted", "deleted"],
  ]) {
    const notes = [];
    const db = fixture({ people });
    assert.equal(
      await move(db, { ...data, skip: { [skip]: true } }, "dry-run", (message) =>
        notes.push(message),
      ),
      0,
    );
    assert.deepEqual(notes, ["row 1: " + reason]);
    assert(!db.statements.some(([s]) => s.startsWith("INSERT")));
  }
});
test("the move accepts only a snapshot array, even for iterable lookalikes", async () => {
  const db = fixture({ history: [], aliases: [] });
  await assert.rejects(
    move(db, { ...data, users: { length: 1, entries: () => [user].entries() } }, "dry-run"),
  );
  assert.equal(db.statements.length, 0);
});
test("return checks reject unproven or inconsistent identities and stale access", async () => {
  async function run({
    host = {},
    prior = {},
    target = {},
    remaining = "",
    home = true,
    mode = "return-check",
  } = {}) {
    const calls = [];
    const db = {
      async query(sql, params) {
        calls.push([sql, params]);
        if (sql.startsWith("SELECT l.subject"))
          return {
            rows: [
              {
                ...links[1],
                email: user.email,
                verified: true,
                principal: a,
                legacy_account_id: "home",
                ...host,
              },
            ],
          };
        if (sql.startsWith("SELECT person_id,subject"))
          return { rows: prior ? [{ ...links[0], ...prior }] : [] };
        if (sql.startsWith("SELECT email,"))
          return { rows: target ? [{ email: user.email, verified: true, ...target }] : [] };
        if (sql.includes("public.accounts")) return { rowCount: home ? 1 : 0 };
        if (sql.startsWith("SELECT FROM neon_auth."))
          return { rowCount: remaining && sql.includes(remaining) ? 1 : 0 };
        return { rows: [] };
      },
    };
    await move(db, { old, next }, mode);
    return calls;
  }
  for (const changes of [
    { host: { principal_id: a } },
    { prior: { person_id: "other" } },
    { prior: { hosted: true } },
    { prior: { subject: "changed" } },
    { prior: null, mode: "return", host: { principal: b } },
    { prior: null },
    { host: { revoked: true } },
    { prior: { revoked: true } },
    { host: { principal: "other" }, mode: "return" },
    { host: { verified: false } },
    { host: { email: null }, mode: "return" },
    { host: { principal: b } },
    { target: { email: "changed@example.com" } },
    { target: { verified: false } },
    { host: { deleted_at: new Date(), revoked: true }, prior: { revoked: true } },
    { host: { deleted_at: new Date() }, prior: { revoked: true }, target: null },
    { host: { deleted_at: new Date(), revoked: true }, target: null },
    { remaining: "session" },
    { remaining: "account" },
    { home: false },
    { home: false, mode: "return" },
  ])
    await assert.rejects(run(changes), /row 1:/);
  for (const mode of ["return", "return-dry-run", "return-check"]) {
    const calls = await run({ mode });
    assert.equal(calls.at(-1)[0], mode === "return" ? "COMMIT" : "ROLLBACK");
    if (mode === "return-check")
      assert(!calls.some(([sql]) => /^(UPDATE|DELETE|INSERT)/.test(sql)));
    else {
      for (const table of ["session", "account", "verification"])
        assert(
          calls.some(([sql]) => sql.startsWith("DELETE FROM neon_auth.") && sql.includes(table)),
        );
      assert(
        calls.some(
          ([sql]) =>
            sql.startsWith("UPDATE public.accounts") && sql.includes("AND principal_id=$4"),
        ),
      );
      assert(calls.some(([sql]) => sql.includes('b."accountId"=a."accountId"')));
    }
  }
  const removed = await run({ mode: "return", host: { revoked: true, principal: null } });
  assert(removed.some(([sql]) => sql.startsWith('DELETE FROM neon_auth."user"')));
  assert(
    removed.some(([sql]) =>
      sql.startsWith("UPDATE public.signin_links SET revoked=true WHERE person_id=$1"),
    ),
  );
  const added = await run({ mode: "return", host: { principal: b }, prior: null, target: null });
  assert(added.some(([sql]) => sql.startsWith("INSERT INTO public.signin_links")));
  assert(added.some(([sql]) => sql.startsWith('INSERT INTO neon_auth."user"')));
});
