import { createHash } from "node:crypto";

function prefix(ip) {
  if (!ip.includes(":")) return ip;
  try {
    const canonical = new URL("http://[" + ip + "]/").hostname.slice(1, -1);
    const mapped = canonical.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/);
    if (mapped) {
      const [high, low] = mapped.slice(1).map((part) => parseInt(part, 16));
      return [high >> 8, high & 255, low >> 8, low & 255].join(".");
    }
    const [start, end] = canonical.split("::");
    const fields = (part) => (part ? part.split(":") : []);
    const first = fields(start),
      last = fields(end);
    return (
      [...first, ...Array(8 - first.length - last.length).fill("0"), ...last]
        .slice(0, 4)
        .join(":") + "/64"
    );
  } catch {
    return "unknown";
  }
}
export const sends = (path) =>
  path === "/email-otp/send-verification-otp" || path === "/email-otp/request-password-reset";
const checks = (path) =>
  ["/sign-in/email-otp", "/email-otp/verify-email", "/email-otp/reset-password"].includes(path);
// One network's tries come first and stay small. What an address allows in total is
// higher, so one stranger cannot use it up. Both keep guessing hopeless: 200 tries a
// day at eight digits. See docs/SIGN_IN_RULES.md for the chance per year.
const MINUTE = 60,
  HOUR = 3600,
  DAY = 86400;
const allowances = {
  code: {
    near: [
      [20, MINUTE],
      [10, HOUR],
      [30, DAY],
    ],
    total: [
      [60, HOUR],
      [200, DAY],
    ],
  },
  send: {
    near: [
      [20, MINUTE],
      [6, HOUR],
      [20, DAY],
    ],
    total: [
      [20, HOUR],
      [60, DAY],
    ],
  },
  password: {
    near: [
      [20, MINUTE],
      [200, DAY],
    ],
    total: [
      [60, MINUTE],
      [2000, DAY],
    ],
  },
};
/** `known` is the key of a browser this person signed in with before. */
export async function reserve(db, ip, email, path, refuse, known) {
  const family = sends(path)
    ? "send"
    : checks(path)
      ? "code"
      : path === "/sign-in/email"
        ? "password"
        : "address";
  const address = email?.trim().toLowerCase();
  const reservations = [],
    windows = [["ip", prefix(ip), 180, MINUTE]];
  const add = (kind, value, caps) => {
    for (const [cap, seconds] of caps) windows.push([kind, value, cap, seconds]);
  };
  if (!address || family === "address") add(family, address, [[20, MINUTE]]);
  else if (known) add(family + ":known", known, allowances[family].near);
  else {
    add(family + ":near", prefix(ip) + " " + address, allowances[family].near);
    add(family, address, allowances[family].total);
  }
  for (const [kind, value, cap, seconds] of windows) {
    if (!value) continue;
    const key = createHash("sha256").update([kind, seconds, value].join(":")).digest("hex");
    const result = await db.query(
      `INSERT INTO budget(bucket,starts,hits) VALUES ($1,now(),1)
      ON CONFLICT(bucket) DO UPDATE SET
       starts=CASE WHEN budget.starts<=now()-make_interval(secs=>$3) THEN now() ELSE budget.starts END,
       hits=CASE WHEN budget.starts<=now()-make_interval(secs=>$3) THEN 1 ELSE budget.hits+1 END
      WHERE budget.starts<=now()-make_interval(secs=>$3) OR budget.hits<$2
      RETURNING starts::text`,
      [key, cap, seconds],
    );
    if (!result.rowCount) refuse(429, "RATE_LIMIT");
    if (/^(?:code|password)/.test(kind) && seconds > MINUTE)
      reservations.push([key, result.rows[0].starts]);
  }
  // Reserve before verification to include concurrent attempts. A successful
  // code or password refunds their own windows only, even if a window just rolled over.
  return async () => {
    for (const pair of reservations)
      await db.query(
        "UPDATE budget SET hits=hits-1 WHERE bucket=$1 AND starts=$2 AND hits>0",
        pair,
      );
  };
}
