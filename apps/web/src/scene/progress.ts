import type { components } from "@twin/contracts";
import { read, sceneBase, sceneHeaders, SceneError } from "./api";

type StepProgress = components["schemas"]["StepProgress"];
export type Step = StepProgress["step"];
export type FailedStep = NonNullable<StepProgress["failedStep"]>;
export type JobProgress = StepProgress &
  Required<Pick<StepProgress, "fraction" | "failedStep" | "error">>;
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
  /** When each camera was on. Absent on an older API. */
  sensors?: { id: string; spans: { start: string; end: string }[] }[];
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
  return (body.options as ImproveOption[]).filter(
    (option) =>
      option &&
      typeof option.label === "string" &&
      option.label.length > 0 &&
      Array.isArray(option.usd) &&
      option.usd.length === 2 &&
      option.usd.every(Number.isFinite) &&
      option.usd[0] >= 0 &&
      option.usd[0] <= option.usd[1] &&
      Number.isFinite(option.minutes) &&
      option.minutes >= 0,
  );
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
      return {
        spans: body.spans,
        lastChangeAt: body.lastChangeAt ?? null,
        sensors: Array.isArray(body.sensors) ? body.sensors : [],
      };
    },
  );
}

type Stage = NonNullable<StepProgress["stage"]>;
const named: Record<Stage, string> = {
  aligning: "Aligning photos",
  first: "First model",
  final: "Final model",
};

export function phaseOf(job: Pick<JobProgress, "step" | "stage">) {
  if (job.step === "uploading") return "Uploading";
  const stage = stageOf(job);
  if (stage === "aligning") return "Aligning";
  return stage ? "Building" : null;
}

export function progressWord(job: JobProgress) {
  if (job.step === "failed")
    return job.failedStep === "uploading" ? "Upload failed" : "Scan failed";
  if (job.pace === "waiting") return "Waiting";
  if (job.pace === "restarting") return "Restarting";
  if (job.step === "uploading" && fractionOf(job) === 1) return "Uploaded";
  return phaseOf(job) ?? label(job);
}

/** Only describe the stages the server has scheduled. */
export function stagesOf(job: JobProgress) {
  return job.stages?.map((each) => named[each]).join(", ");
}

function stageOf(job: Pick<JobProgress, "step" | "stage">): Stage | null {
  if (job.stage) return job.stage;
  if (job.step === "aligning") return "aligning";
  return job.step === "meshing" || job.step === "texturing" ? "final" : null;
}

/** A stage's own share, never the whole-job estimate in its place. */
export function fractionOf(
  job: Pick<JobProgress, "fraction" | "stage" | "stageFraction" | "confirmedBytes" | "totalBytes">,
) {
  const value = job.stage ? job.stageFraction : job.fraction;
  if (value == null || !Number.isFinite(value)) return null;
  const { confirmedBytes, totalBytes } = job;
  const limit =
    !job.stage &&
    confirmedBytes != null &&
    totalBytes != null &&
    totalBytes > 0 &&
    Number.isFinite(confirmedBytes)
      ? confirmedBytes / totalBytes
      : 1;
  return Math.max(0, Math.min(1, value, limit));
}

const left = (seconds: number) =>
  (seconds < 60
    ? `${Math.max(1, Math.ceil(seconds))}\u00a0s`
    : `${Math.ceil(seconds / 60)}\u00a0min`) + "\u00a0left";

const failures: Record<FailedStep, string> = {
  uploading: "Upload failed",
  aligning: "Alignment failed",
  meshing: "Mesh failed",
  texturing: "Texturing failed",
};
/** The server's word for a model refused because the scan's parts don't fit together. */
const AGAIN = "Scan again";

/** One step's words: "Uploading 42%", "Final model 71% · 5 min left", "Mesh failed". */
export function label(
  job: Pick<JobProgress, "step" | "fraction" | "failedStep"> &
    Partial<
      Pick<
        JobProgress,
        | "error"
        | "confirmedBytes"
        | "totalBytes"
        | "bytesPerSecond"
        | "stage"
        | "stageFraction"
        | "remainingS"
        | "pace"
      >
    >,
) {
  if (job.step === "failed" && job.error === AGAIN) return AGAIN;
  if (job.step === "failed") return job.failedStep ? failures[job.failedStep] : "Failed";
  if (job.step === "ready") return "Ready";
  if (job.step === "preparing") return "Preparing";
  if (job.pace === "waiting") return "Waiting to start";
  if (job.pace === "restarting") return "Restarting";
  const stage = stageOf(job);
  const name = stage ? named[stage] : "Uploading";
  const fraction = fractionOf(job);
  // Like the phone, reserve 100% for the final acknowledged byte.
  if (!stage && fraction === 1) return "Uploaded";
  const text = fraction === null ? name : `${name} ${Math.floor(fraction * 100)}%`;
  if (stage) {
    if (job.pace === "slow") return text + " · slow";
    return job.remainingS == null ? text : `${text} · ${left(job.remainingS)}`;
  }
  const { bytesPerSecond: rate, confirmedBytes, totalBytes } = job;
  if (
    !rate ||
    !Number.isFinite(rate) ||
    rate <= 0 ||
    confirmedBytes == null ||
    totalBytes == null ||
    confirmedBytes >= totalBytes
  )
    return text;
  const seconds = Math.ceil((totalBytes - confirmedBytes) / rate);
  if (!Number.isFinite(seconds) || seconds <= 0) return text;
  const speed = rate < 50_000 ? "<0.1" : (rate / 1_000_000).toFixed(1);
  return `${text} · ${speed} MB/s · ${left(seconds)}`;
}

/** Follow the latest improvement when there is one. */
export function current(progress: ScanProgress): JobProgress {
  return progress.improve ?? progress;
}
export const finished = (job: JobProgress) => job.step === "ready" || job.step === "failed";

/** "$1–3", "$0.5–1.5", "$2". */
export function dollars([lo, hi]: [number, number]) {
  const money = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/0$/, ""));
  return "$" + (lo === hi ? money(lo) : money(lo) + "–" + money(hi));
}
