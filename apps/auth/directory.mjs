// Only the Users resource is exposed. Identity products write the same request in
// different ways and add attributes of their own. Read any of them into the few
// attributes used here, so nothing unread reaches the library. The plugin parses
// SCIM and enforces credential scopes; the write transaction checks its result.
const CORE = "urn:ietf:params:scim:schemas:core:2.0:User",
  PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp",
  TEXTS = ["displayName", "externalId", "title", "preferredLanguage", "locale"],
  NAMES = [
    "formatted",
    "givenName",
    "familyName",
    "middleName",
    "honorificPrefix",
    "honorificSuffix",
  ];
const known = (names, name) => names.find((n) => n.toLowerCase() === name.toLowerCase());

export async function directory(db, env, req, input, path, refuse) {
  const source = JSON.parse(env.AUTH_DIRECTORY ?? "[]").find(
    (c) => c.token && "Bearer " + c.token === req.headers.get("authorization"),
  );
  if (!source) refuse(401);
  // Attribute names ignore letter case; naming one twice is ambiguous.
  function fields(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) refuse(400);
    const found = Object.create(null);
    for (const [k, v] of Object.entries(value)) {
      const name = k.trim().toLowerCase();
      if (Object.hasOwn(found, name)) refuse(400);
      found[name] = v;
    }
    return found;
  }
  const single = (v) => (Array.isArray(v) && v.length === 1 ? v[0] : v);
  function truth(value) {
    const v = single(value),
      text = typeof v === "string" ? v.trim().toLowerCase() : v;
    if (text === true || text === "true") return true;
    if (text === false || text === "false") return false;
    refuse(400);
  }
  // One attribute at a time: [path without the core schema, value].
  function flat(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) refuse(400);
    return Object.entries(value).flatMap(([k, v]) => {
      const name = k.trim(),
        core = name.toLowerCase().startsWith(CORE.toLowerCase());
      if (core && name.length === CORE.length) return flat(v);
      return [[core ? name.slice(CORE.length + 1) : name, v]];
    });
  }
  const id = path.split("/")[4],
    patch = req.method === "PATCH",
    writes = patch || ["POST", "PUT"].includes(req.method);
  let changes = [];
  if (patch) {
    const list = fields(input).operations;
    if (!Array.isArray(list) || !list.length) refuse(400);
    for (const item of list) {
      const { op: name = "replace", path: target, value } = fields(item),
        op = String(name).toLowerCase();
      if (!["replace", "add", "remove"].includes(op)) refuse(400);
      if (target !== undefined && typeof target !== "string") refuse(400);
      if (op === "remove" && !target) refuse(400);
      for (const [to, v] of target ? flat({ [target]: value }) : flat(value))
        changes.push({ op, to, value: v });
    }
  } else if (writes) changes = flat(input).map(([to, value]) => ({ op: "replace", to, value }));

  // Taking access away works in every shape and on a lapsed plan. It wins over the
  // rest of its request, which is not applied.
  const off = ({ op, to, value }) =>
    op !== "remove" &&
    to.toLowerCase() === "active" &&
    String(single(value)).trim().toLowerCase() === "false";
  if (id && changes.some(off))
    return {
      deactivate: true,
      input: { schemas: [PATCH], Operations: [{ op: "replace", path: "active", value: false }] },
    };
  const removal = req.method === "DELETE";
  if (!removal && !(await db.query("SELECT directory_enabled($1) AS ok", [source.id])).rows[0]?.ok)
    refuse(403);
  if (!writes) return { input };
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
    return value;
  }
  function emails(value) {
    const list = Array.isArray(value) ? value : [value];
    if (!list.length) refuse(400);
    return list.map((item) => {
      const { value: at, type, primary } = fields(item),
        first = primary == null ? undefined : truth(primary);
      address(at, first === true || list.length === 1);
      return {
        value: at,
        ...(type ? { type } : {}),
        ...(first === undefined ? {} : { primary: first }),
      };
    });
  }
  function read(to, value) {
    const [root, part] = to.split("."),
      name = known(["userName", "active", "emails", "name", ...TEXTS], root);
    if (name === "userName" && !part) return [name, address(single(value), true)];
    if (name === "active" && !part) return [name, truth(value)];
    if (name === "emails" && !part) return [name, emails(value)];
    // A single address by its kind: it can only repeat the login.
    if (/^emails\s*(\[|\.)/i.test(to)) {
      if (!patch) refuse(400);
      return [to, address(single(value), true)];
    }
    if (name === "name" && !part) {
      const parts = Object.entries(fields(value))
        .map(([k, v]) => [known(NAMES, k), v])
        .filter(([k, v]) => k && v != null && v !== "");
      return parts.length ? [name, Object.fromEntries(parts)] : null;
    }
    if (name === "name" && patch && known(NAMES, part))
      return ["name." + known(NAMES, part), single(value)];
    return TEXTS.includes(name) && !part ? [name, single(value)] : null;
  }
  const kept = [];
  for (const { op, to, value } of changes) {
    // No value takes an attribute away. A login, address or status cannot be taken away.
    const [root, part] = to.split(/[.[]/);
    if (op === "remove" || ((value == null || value === "") && !known(["userName"], root))) {
      const fixed = patch ? ["userName", "active", "emails", "externalId"] : ["userName", "emails"];
      if (known(fixed, root.trim())) refuse(400);
      const name = part ? "name." + known(NAMES, part) : known(TEXTS, root);
      if (patch && (TEXTS.includes(name) || (known(["name"], root) && known(NAMES, part ?? ""))))
        kept.push({ op: "remove", path: name });
      continue;
    }
    const [name, v] = read(to, value) ?? [];
    if (name) kept.push({ op, path: name, value: v });
  }
  if (patch) return { input: { schemas: [PATCH], Operations: kept } };

  const resource = { schemas: [CORE] };
  for (const { path: name, value } of kept) {
    if (Object.hasOwn(resource, name)) refuse(400);
    resource[name] = value;
  }
  address(resource.userName, true);
  login ??= resource.userName.toLowerCase();
  if (resource.emails) emails(resource.emails);
  // The library follows a deleted entry's external id to its old person. Once that
  // person has another address, the id belongs to whoever the directory names now.
  if (req.method === "POST" && typeof resource.externalId === "string")
    await db.query(
      `DELETE FROM "scimIdentityTombstone" t USING "user" u WHERE t."connectionId"=$1
          AND t."externalId"=$2 AND u.id=t."userId" AND u.email<>$3`,
      [source.id, resource.externalId, login],
    );
  return { input: resource };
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
