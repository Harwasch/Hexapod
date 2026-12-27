/**
 * The /report form: what it checks, and how a report is sent, to `POST /api/v1/reports`
 * (apps/api/app/api/v1/reports.py). Our own API and database; no outside service.
 */
import type { ReportCreate } from "@twin/contracts";

import { EMAIL } from "@/landing/form";

export type Report = Required<{ [K in keyof ReportCreate]: string }>;

/** The place a report link names (`/report?place=<id>`, src/scene/legal.ts), or "". */
export function placeFrom(search: string): string {
  const place = new URLSearchParams(search).get("place") ?? "";
  return /^[\w-]{1,64}$/.test(place) ? place : "";
}

/** The first field to correct and what to say about it; null when the report is complete. */
export function check(report: Report): { field: "reason" | "email"; message: string } | null {
  if (report.reason.trim() === "") return { field: "reason", message: "Enter a reason." };
  const email = report.email.trim();
  if (email !== "" && (!EMAIL.test(email) || email.includes("..")))
    return { field: "email", message: "Enter an email like name@example.com." };
  return null;
}

/** Sends a complete report. Null when it was received, otherwise what to tell the person. */
export async function send(
  report: Report,
  { base = "", fetchImpl = (input: string, init: RequestInit) => fetch(input, init) } = {},
): Promise<string | null> {
  try {
    const response = await fetchImpl(`${base}/api/v1/reports`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ ...report, email: report.email.trim() || null }),
    });
    if (response.ok) return null;
    if (response.status === 429) return "Too many reports. Try again in a minute.";
    if (response.status === 422) return "Could not send. Check the form.";
    return "Could not send. Try again later.";
  } catch {
    return "Could not send. Check your connection.";
  }
}
