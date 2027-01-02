import { describe, expect, it, vi } from "vitest";

import {
  createReporter,
  envelope,
  MAX_EVENTS,
  parseDsn,
  scrub,
  startErrorReporting,
  withReporting,
} from "@/lib/errorReport";

const DSN = "https://abc123@o42.ingest.us.sentry.io/4507";

describe("errorReport", () => {
  it("turns a DSN into the envelope endpoint and refuses anything else", () => {
    expect(parseDsn(DSN)?.endpoint).toBe(
      "https://o42.ingest.us.sentry.io/api/4507/envelope/?sentry_version=7&sentry_key=abc123",
    );
    for (const bad of [
      undefined,
      "",
      "http://abc@x.io/1",
      "https://x.io/1",
      "https://k@x.io/notanumber",
      "nope",
    ]) {
      expect(parseDsn(bad)).toBeNull();
    }
  });

  it("scrubs presigned queries, handoff fragments and bearer tokens", () => {
    const text =
      "GET https://r2.example/scan.mp4?X-Amz-Signature=deadbeef failed; open https://x.dev/upload.html#h1.0123456789abcdef0123456789abcdef.1.2.sig with Bearer sk_live_123";
    const out = scrub(text);
    expect(out).not.toMatch(/deadbeef|X-Amz|sk_live|#h1\./);
    expect(out).toContain("https://r2.example/scan.mp4");
    expect(out).toContain("Bearer [redacted]");
  });

  it("writes one Sentry envelope: header, item header, event", () => {
    const dsn = parseDsn(DSN)!;
    const [header, item, event] = envelope(
      dsn,
      { type: "TypeError", message: "x is undefined", stack: "at f (https://a.dev/x.js?v=1:1:2)" },
      {
        environment: "staging",
        release: "abc",
        page: "https://a.dev/scene.html?token=s#frag",
        now: new Date(0),
      },
    )
      .split("\n")
      .map((line) => JSON.parse(line) as Record<string, unknown>);
    expect(header).toMatchObject({ dsn: DSN, sent_at: "1970-01-01T00:00:00.000Z" });
    expect(item).toEqual({ type: "event" });
    expect(event).toMatchObject({
      level: "error",
      environment: "staging",
      release: "abc",
      request: { url: "https://a.dev/scene.html" },
      exception: { values: [{ type: "TypeError", value: "x is undefined" }] },
    });
    expect(JSON.stringify(event)).not.toContain("v=1");
  });

  it("sends each message once and at most MAX_EVENTS a page", () => {
    const send = vi.fn();
    const report = createReporter(parseDsn(DSN)!, { environment: "production", send });
    expect(report({ type: "E", message: "same" })).toBe(true);
    expect(report({ type: "E", message: "same" })).toBe(false);
    for (let i = 0; i < MAX_EVENTS * 2; i += 1) report({ type: "E", message: `m${i}` });
    expect(send).toHaveBeenCalledTimes(MAX_EVENTS);
  });

  it("forwards log.error, keeps the console line, ignores warnings", () => {
    const report = vi.fn(() => true);
    const inner = vi.fn();
    const sink = withReporting(report, inner);
    sink({ level: "warn", scope: "s", message: "slow", at: 0 });
    sink({
      level: "error",
      scope: "room",
      message: "join failed",
      data: { error: new RangeError("bad") },
      at: 0,
    });
    expect(inner).toHaveBeenCalledTimes(2);
    expect(report).toHaveBeenCalledTimes(1);
    expect(report).toHaveBeenCalledWith(
      expect.objectContaining({ type: "RangeError", message: "join failed: bad", scope: "room" }),
    );
  });

  it("does nothing without a DSN", () => {
    expect(startErrorReporting({})).toBe(false);
  });
});

it("omits account verification details from exception reports", () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  try {
    const value = crypto.randomUUID().replaceAll("-", "");
    for (const text of [
      "otp=" + value,
      JSON.stringify({ token: value }),
      "Set-Cookie: session=" + value,
      "X-Sign-In-Proof: " + value,
      `${Date.now()}.r1.${value}.${value}${value}`,
    ])
      expect(scrub(text)).not.toContain(value);
  } finally {
    vi.unstubAllEnvs();
  }
});
