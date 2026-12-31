// Only the Users resource is exposed. The plugin parses SCIM and enforces
// credential scopes. Recheck its normalized result in the write transaction.
export async function directory(db, env, req, input, path, refuse) {
  const source = JSON.parse(env.AUTH_DIRECTORY ?? "[]").find(
    (c) => c.token && "Bearer " + c.token === req.headers.get("authorization"),
  );
  if (!source) refuse(401);
  const id = path.split("/")[4];
  const operations = input.Operations;
  const removal =
    req.method === "DELETE" ||
    (req.method === "PATCH" &&
      Array.isArray(operations) &&
      operations.length === 1 &&
      operations[0]?.op?.toLowerCase() === "replace" &&
      operations[0].path === "active" &&
      operations[0].value === false);
  if (
    req.method === "PATCH" &&
    Array.isArray(operations) &&
    operations.length === 1 &&
    operations[0]?.op?.toLowerCase() === "replace" &&
    operations[0].path === undefined &&
    operations[0].value?.active === false &&
    Object.keys(operations[0].value).length === 1
  )
    return true;
  const replacement = req.method === "PUT" && input.active === false;
  if (
    !removal &&
    !replacement &&
    !(await db.query("SELECT directory_enabled($1) AS ok", [source.id])).rows[0]?.ok
  )
    refuse(403);
  if (removal || req.method === "GET") return;
  const scope = (await db.query("SELECT directory_scope($1,NULL) AS info", [source.id])).rows[0]
    ?.info;
  if (!scope?.domain) refuse(403);
  let login;
  if (id) {
    login = (
      await db.query(
        'SELECT lower("primaryEmail") AS email FROM "scimUser" WHERE "connectionId"=$1 AND id=$2',
        [source.id, id],
      )
    ).rows[0]?.email;
    if (!login) refuse(404);
  }
  function address(value, primary) {
    if (
      typeof value !== "string" ||
      value.length > 320 ||
      !/^\S+@[a-zA-Z0-9.-]+$/.test(value) ||
      value.split("@").length !== 2 ||
      value.split("@")[1].toLowerCase() !== scope.domain.toLowerCase()
    )
      refuse(403);
    if (primary && login && login !== value.toLowerCase()) refuse(409);
  }
  function emails(values) {
    if (!Array.isArray(values) || !values.length) refuse(400);
    for (const e of values) address(e?.value, false);
    for (const e of values) address(e?.value, e?.primary === true || values.length === 1);
  }
  function profile(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) refuse(400);
    for (const [k, v] of Object.entries(value)) {
      if (k === "userName") address(v, true);
      else if (k === "emails") emails(v);
      else if (
        ![
          "schemas",
          "name",
          "displayName",
          "externalId",
          "active",
          "title",
          "preferredLanguage",
          "locale",
        ].includes(k)
      )
        refuse(400);
    }
  }
  if (req.method === "PATCH") {
    if (!Array.isArray(operations) || !operations.length) refuse(400);
    for (const op of operations) {
      if (!op || !["replace", "add"].includes(op.op?.toLowerCase())) refuse(400);
      if (op.path === undefined) profile(op.value);
      else if (typeof op.path === "string") profile({ [op.path]: op.value });
      else refuse(400);
    }
  } else {
    address(input.userName, true);
    login ??= input.userName.toLowerCase();
    profile(input);
    // The library follows a deleted entry's external id to its old person. Once that
    // person has another address, the id belongs to whoever the directory names now.
    if (req.method === "POST" && typeof input.externalId === "string")
      await db.query(
        `DELETE FROM "scimIdentityTombstone" t USING "user" u WHERE t."connectionId"=$1
          AND t."externalId"=$2 AND u.id=t."userId" AND u.email<>$3`,
        [source.id, input.externalId, login],
      );
  }
  return replacement;
}

export async function directoryIdentity(db, { connectionId, resource }) {
  const {
    rows: [user],
  } = await db.query(
    `SELECT u.id FROM "user" u,LATERAL directory_scope($2,u.id) AS scope WHERE u.email=lower($1)
        AND ((u."emailVerified" AND ((scope->>'member')::boolean OR (scope->>'returning')::boolean))
          OR directory_unused($2,u.id))`,
    [resource.primaryEmail, connectionId],
  );
  return user ? { action: "link", userId: user.id, profile: "preserve" } : { action: "create" };
}
