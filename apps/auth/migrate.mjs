import { createHash } from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import pg from "pg";

export async function migrate(connectionString) {
  if (!connectionString) throw Error("Migration connection required");
  const db = new pg.Client({ connectionString });
  await db.connect();
  try {
    await db.query("BEGIN");
    const {
      rows: [who],
    } = await db.query("SELECT current_user AS name, current_schema AS schema");
    if (who.name !== "signin_migrator" || who.schema !== "auth")
      throw Error("Wrong migration role or schema");
    await db.query("SELECT pg_advisory_xact_lock(hashtext('auth.schema'))");
    await db.query(
      "CREATE TABLE IF NOT EXISTS auth.migrations (name text PRIMARY KEY, checksum text NOT NULL)",
    );
    const dir = new URL("./sql/", import.meta.url);
    const files = (await readdir(dir)).filter((x) => x.endsWith(".sql")).sort();
    const { rows } = await db.query("SELECT * FROM auth.migrations ORDER BY name");
    if (rows.length > files.length) throw Error("Missing migration");
    for (const [i, name] of files.entries()) {
      const sql = await readFile(new URL(name, dir), "utf8");
      const checksum = createHash("sha256").update(sql).digest("hex");
      if (rows[i]) {
        if (rows[i].name !== name || rows[i].checksum !== checksum)
          throw Error("Migration history changed");
      } else {
        await db.query(sql);
        await db.query("INSERT INTO auth.migrations VALUES ($1,$2)", [name, checksum]);
      }
    }
    await db.query("COMMIT");
  } finally {
    await db.end();
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  await migrate(process.env.AUTH_MIGRATION_URL).catch(() => {
    console.error("Sign-in migration failed");
    process.exitCode = 1;
  });
