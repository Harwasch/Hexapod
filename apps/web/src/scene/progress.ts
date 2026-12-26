import { read, sceneBase, sceneHeaders, SceneError } from "./api";

/*
 * Scan progress, Make it better and activity spans (live-clarity contracts §2–§4).
 * TODO(live-clarity): these are local copies of the API worker's schemas, written to the
 * contract word for word. Swap them for `components["schemas"][…]` from @twin/contracts once
 * the regenerated openapi.json lands.
 */
export type Step =
  "preparing" | "uploading" | "aligning" | "meshing" | "texturing" | "ready" | "failed";
export type FailedStep = "uploading" | "aligning" | "meshing" | "texturing";
export interface JobProgress {
  step: Step;
  /** 0..1 within the step, or null when unknown. */
  fraction: number | null;
  failedStep: FailedStep | null;
  error: string | null;
  updatedAt: string;
}
export type ScanProgress = JobProgress & { improve: JobProgress | null };
export interface ImproveOption {
  id: "detail" | "texture" | "area";
  label: string;
  usd: [number, number];
  minutes: number;
  needsFocus?: boolean;
}
export interface Focus {
  center: [number, number, number];
  radiusM: number;
}
export interface Activity {
  spans: { start: string; end: string }[];
  lastChangeAt: string | null;
}

const scanBase = (scene: string, scan: string) =>
  sceneBase(scene) + "/scans/" + encodeURIComponent(scan);

const known = new Set<string>([
  "preparing",
  "uploading",
  "aligning",
  "meshing",
  "texturing",
  "ready",
  "failed",
]);
const isJob = (value: unknown): value is JobProgress =>
  typeof value === "object" &&
  value !== null &&
  known.has((value as { step?: unknown }).step as string) &&
  typeof (value as JobProgress).updatedAt === "string";

/** Anything but the contract's shape reads as "no progress route" (an older API). */
const unknown = () => new SceneError(404);

export async function readProgress(scene: string, scan: string, signal: AbortSignal) {
  const body = await read<unknown>(scanBase(scene, scan) + "/progress", signal);
  if (!isJob(body)) throw unknown();
  const improve = (body as ScanProgress).improve;
  return { ...body, improve: isJob(improve) ? improve : null } as ScanProgress;
}

export async function readImproveOptions(scene: string, scan: string, signal: AbortSignal) {
  const body = await read<{ options?: unknown }>(
    scanBase(scene, scan) + "/improve-options",
    signal,
  );
  if (!Array.isArray(body.options)) throw unknown();
  return body.options as ImproveOption[];
}

export async function improve(
  scene: string,
  scan: string,
  option: ImproveOption["id"],
  focus: Focus | null,
) {
  const response = await fetch(scanBase(scene, scan) + "/improve", {
    method: "POST",
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ option, focus }),
  });
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as { jobId?: string };
}

export function readActivity(scene: string, from: number, to: number, signal: AbortSignal) {
  const query = new URLSearchParams({
    from: new Date(from).toISOString(),
    to: new Date(to).toISOString(),
  });
  return read<Partial<Activity>>(sceneBase(scene) + "/activity?" + query.toString(), signal).then(
    (body) => {
      if (!Array.isArray(body.spans)) throw unknown();
      return { spans: body.spans, lastChangeAt: body.lastChangeAt ?? null };
    },
  );
}

/** The step bar, in order. `failed` is not a step: it marks the one that failed. */
export const steps = ["uploading", "aligning", "meshing", "texturing", "ready"] as const;
const names: Record<Step, string> = {
  preparing: "Preparing",
  uploading: "Uploading",
  aligning: "Aligning photos",
  meshing: "Building mesh",
  texturing: "Texturing",
  ready: "Ready",
  failed: "Failed",
};
const failures: Record<FailedStep, string> = {
  uploading: "Upload failed",
  aligning: "Alignment failed",
  meshing: "Mesh failed",
  texturing: "Texturing failed",
};

/** One step's words: "Uploading 42%", "Building mesh", "Mesh failed". */
export function label(job: Pick<JobProgress, "step" | "fraction" | "failedStep">) {
  if (job.step === "failed") return job.failedStep ? failures[job.failedStep] : names.failed;
  const percent =
    job.fraction !== null && job.step !== "ready" && Number.isFinite(job.fraction)
      ? " " + String(Math.round(Math.min(1, Math.max(0, job.fraction)) * 100)) + "%"
      : "";
  return names[job.step] + percent;
}
export const stepName = (step: Step) => names[step];

/** The job the bar follows: a running Make it better job, else the scan's own build. */
export function current(progress: ScanProgress): JobProgress {
  return progress.improve ?? progress;
}
export const finished = (job: JobProgress) => job.step === "ready" || job.step === "failed";

/** "$1–3", "$0.5–1.5", "$2". */
export function dollars([lo, hi]: [number, number]) {
  const money = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/0$/, ""));
  return "$" + (lo === hi ? money(lo) : money(lo) + "–" + money(hi));
}
