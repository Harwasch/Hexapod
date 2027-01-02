/**
 * Errors from people's browsers, sent to Sentry when `VITE_SENTRY_DSN` is set.
 *
 * No SDK: an error is one HTTP POST of Sentry's envelope format, and the SDK would add
 * ~30 kB to every entry point (and a lockfile change) for features nobody here uses yet
 * (sessions, replays, tracing). What this sends:
 *
 * - uncaught errors and unhandled promise rejections (`window` listeners);
 * - every `log.error(...)` (the `@/lib/log` sink, which still prints to the console).
 *
 * What it never sends: a URL's query string or fragment (a presigned link's signature is
 * a working credential, and `/upload.html#token` carries the phone handoff), bearer
 * tokens, or more than `MAX_EVENTS` events per page load (an error in a render loop would
 * otherwise send sixty a second). The same message is sent once.
 */

import { consoleSink, type LogEvent, type LogSink, setLogSink } from "./log";

export interface Dsn {
  endpoint: string;
  key: string;
  dsn: string;
}

export const MAX_EVENTS = 10;

/** `https://<key>@<host>/<project>` -> the envelope endpoint, or null for anything else. */
export function parseDsn(dsn: string | undefined): Dsn | null {
  if (!dsn) return null;
  try {
    const url = new URL(dsn);
    const project = url.pathname.replace(/^\/+|\/+$/g, "");
    if (url.protocol !== "https:" || !url.username || !/^\d+$/.test(project)) return null;
    return {
      endpoint: `https://${url.host}/api/${project}/envelope/?sentry_version=7&sentry_key=${url.username}`,
      key: url.username,
      dsn,
    };
  } catch {
    return null;
  }
}

/** Credentials out of any text: query strings, fragments, bearer tokens. */
export function scrub(text: string): string {
  if (import.meta.env.VITE_ORGANIZATIONS === "true")
    text = text
      .replace(/\b\d+\.r1\.[0-9a-f]{32}\.[0-9a-f]{64}/g, "[redacted]")
      .replace(
        /\b(?:otp|token|proof|x-sign-in-proof|(?:set-)?cookies?)\b["']?\s*[:=][^\r\n]*/gi,
        "[redacted]",
      );
  return text
    .replace(/(https?:\/\/[^\s?#"'<>]+)[?#][^\s"'<>]*/g, "$1")
    .replace(/\b(bearer)\s+[A-Za-z0-9._~+/=-]+/gi, "$1 [redacted]")
    .replace(/\bh1\.[0-9a-f]{32}\.\d+\.\d+\.[A-Za-z0-9_-]+/g, "h1.[redacted]");
}

export interface Report {
  type: string;
  message: string;
  stack?: string;
  scope?: string;
}

export function envelope(
  dsn: Dsn,
  report: Report,
  context: { environment: string; release?: string; page: string; now: Date },
): string {
  const id = crypto.randomUUID().replace(/-/g, "");
  const event = {
    event_id: id,
    timestamp: context.now.getTime() / 1000,
    platform: "javascript",
    level: "error",
    environment: context.environment,
    ...(context.release ? { release: context.release } : {}),
    request: { url: scrub(context.page) },
    tags: { scope: report.scope ?? "window" },
    exception: { values: [{ type: report.type, value: scrub(report.message) }] },
    ...(report.stack ? { extra: { stack: scrub(report.stack).slice(0, 8000) } } : {}),
  };
  const header = { event_id: id, dsn: dsn.dsn, sent_at: context.now.toISOString() };
  return `${JSON.stringify(header)}\n${JSON.stringify({ type: "event" })}\n${JSON.stringify(event)}`;
}

export type Send = (url: string, body: string) => void;

const beacon: Send = (url, body) => {
  // keepalive so an error on the way out of the page still arrives; never awaited.
  void fetch(url, { method: "POST", body, keepalive: true, credentials: "omit" }).catch(
    () => undefined,
  );
};

export function createReporter(
  dsn: Dsn,
  options: { environment: string; release?: string; send?: Send },
) {
  const send = options.send ?? beacon;
  const seen = new Set<string>();
  let sent = 0;
  return (report: Report): boolean => {
    const id = `${report.type}:${report.message}`;
    if (sent >= MAX_EVENTS || seen.has(id)) return false;
    seen.add(id);
    sent += 1;
    send(
      dsn.endpoint,
      envelope(dsn, report, {
        environment: options.environment,
        release: options.release,
        page: location.href,
        now: new Date(),
      }),
    );
    return true;
  };
}

function fromError(error: unknown): Pick<Report, "type" | "message" | "stack"> {
  if (error instanceof Error)
    return { type: error.name || "Error", message: error.message, stack: error.stack };
  return { type: "Error", message: typeof error === "string" ? error : String(error) };
}

/** Starts reporting for this page. Does nothing without a DSN. Returns whether it started. */
export function startErrorReporting(
  env: {
    VITE_SENTRY_DSN?: string;
    VITE_SENTRY_ENVIRONMENT?: string;
    VITE_RELEASE?: string;
  } = import.meta.env,
): boolean {
  const dsn = parseDsn(env.VITE_SENTRY_DSN);
  if (!dsn || typeof window === "undefined") return false;
  const report = createReporter(dsn, {
    // An empty variable (a workflow passing an unset `vars.`) means the default too.
    environment: env.VITE_SENTRY_ENVIRONMENT?.trim()
      ? env.VITE_SENTRY_ENVIRONMENT.trim()
      : "production",
    release: env.VITE_RELEASE,
  });
  window.addEventListener("error", (event) => {
    report({ ...fromError(event.error ?? event.message) });
  });
  window.addEventListener("unhandledrejection", (event) => {
    report({ ...fromError(event.reason), scope: "promise" });
  });
  setLogSink(withReporting(report));
  return true;
}

/** The console sink, plus a report for every `error`. */
export function withReporting(
  report: (r: Report) => boolean,
  inner: LogSink = consoleSink,
): LogSink {
  return (event: LogEvent) => {
    inner(event);
    if (event.level === "error") {
      const error = event.data?.error;
      const base =
        error === undefined ? { type: "LoggedError", message: event.message } : fromError(error);
      report({
        ...base,
        message: `${event.message}${base.message && base.message !== event.message ? `: ${base.message}` : ""}`,
        scope: event.scope,
      });
    }
  };
}
