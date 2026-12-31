import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { matrix, recordingName, SEED_FORMAT, seedFile, uploadRecording } from "./upload";

const { sent } = vi.hoisted(() => ({ sent: [] as Blob[] }));
vi.mock("@/api/putPart", () => ({
  putPart: (_url: string, blob: Blob, options: { onProgress: (n: number) => void }) => {
    sent.push(blob);
    options.onProgress(blob.size);
    return Promise.resolve("etag" + String(sent.length));
  },
}));

describe("seed poses", () => {
  it("turns a pose into a row-major camera-to-place matrix", () => {
    expect(matrix([1, 2, 3, 0, 0, 0, 1])).toEqual([1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3, 0, 0, 0, 1]);
    // 90 degrees about y: the camera's -z (forward) faces place -x.
    const s = Math.SQRT1_2;
    const m = matrix([0, 0, 0, 0, s, 0, s]);
    const forward = [-(m[2] ?? 0), -(m[6] ?? 0), -(m[10] ?? 0)];
    expect(forward.map((v) => Math.round(v) + 0)).toEqual([-1, 0, 0]);
  });

  it("writes the rows with the frame size and axes", async () => {
    const file = seedFile(
      [{ t: 0.5, c2w: matrix([0, 0, 0, 0, 0, 0, 1]), k: [0.8, 1.4, 0.5, 0.5] }],
      1280,
      720,
    );
    expect(file.name).toBe("seed-poses.json");
    const body = JSON.parse(await file.text()) as Record<string, unknown>;
    expect(body).toMatchObject({ format: SEED_FORMAT, axes: "opengl", width: 1280, height: 720 });
    expect(recordingName("video/mp4;codecs=avc1")).toBe("recording.mp4");
    expect(recordingName("video/webm")).toBe("recording.webm");
  });
});

describe("a recording's upload", () => {
  const calls: { path: string; auth: string | null; body: Record<string, unknown> }[] = [];
  const reports: Record<string, unknown>[] = [];
  beforeEach(() => {
    reports.length = 0;
    sent.length = 0;
    calls.length = 0;
    vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
      const path = url.slice(url.indexOf("/api/v1") + 7);
      const body = JSON.parse(init.body as string) as Record<string, unknown>;
      if (path === "/captures/capture/upload-progress") {
        reports.push(body);
        return Promise.reject(new Error("offline"));
      }
      calls.push({ path, auth: new Headers(init.headers).get("authorization"), body });
      const part = (n: number, next: number | null) => ({
        partSize: 4,
        parts: [{ partNumber: n, url: "https://storage/" + String(n) }],
        nextPartNumber: next,
      });
      const more = path.endsWith("/files") && body.filename === "recording.webm";
      const answer = path.endsWith("/recordings")
        ? { captureId: "capture", token: "first" }
        : path.endsWith("/files")
          ? { file: { id: "file" }, upload: part(1, more ? 2 : null) }
          : part(2, null);
      const headers = { "x-handoff-token": "token" + String(calls.length) };
      return Promise.resolve(new Response(JSON.stringify(answer), { headers }));
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("retries completion on the original recording after a storage outage", async () => {
    const send = fetch;
    const paths: string[] = [];
    let unavailable = true;
    vi.stubEnv("VITE_BILLING", "test");
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      paths.push(url);
      if (url.endsWith("/complete") && unavailable) {
        unavailable = false;
        return new Response(null, { status: 503, headers: { "Retry-After": "0" } });
      }
      return send(url, init);
    });
    try {
      await uploadRecording({
        access: { placeId: "place", key: "wo_pk_x" },
        sensorId: "sensor",
        recording: new Blob(["video"], { type: "video/webm" }),
        startedAt: 0,
        duration: 3,
        seeds: [],
        width: 320,
        height: 240,
        onProgress: () => undefined,
      });
      expect(paths.filter((p) => p.endsWith("/recordings"))).toHaveLength(1);
      expect(paths.filter((p) => p.endsWith("/complete"))).toHaveLength(2);
      expect(paths.at(-1)).toBe(paths.at(-2));
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("sends the recording last, in parts, with the key only where it is taken", async () => {
    const progress: number[] = [];
    await uploadRecording({
      access: { placeId: "place", key: "wo_pk_x" },
      sensorId: "sensor",
      recording: new Blob(["video"], { type: "video/webm" }),
      startedAt: 0,
      duration: 12.5,
      seeds: [{ t: 0, c2w: matrix([0, 0, 0, 0, 0, 0, 1]), k: [1, 1, 0.5, 0.5] }],
      width: 1280,
      height: 720,
      onProgress: (f) => progress.push(f),
    });
    expect(calls[0]).toMatchObject({
      path: "/places/place/browser-camera/sensor/recordings",
      auth: "Bearer wo_pk_x",
      body: { durationS: 12.5, startedAt: "1970-01-01T00:00:00.000Z" },
    });
    // The recording's arrival starts the build, which needs the poses there.
    const names = calls.filter((c) => c.path.endsWith("/files")).map((c) => c.body.filename);
    expect(names).toEqual(["seed-poses.json", "recording.webm"]);
    // Every answer's token is the next call's.
    expect(calls.slice(1).map((c) => c.auth)).toEqual(
      ["first", ...calls.slice(1, -1).map((_, i) => "token" + String(i + 2))].map(
        (t) => "Bearer " + t,
      ),
    );
    expect(sent.slice(1).map((b) => b.size)).toEqual([4, 1]);
    const last = calls.at(-1);
    expect(last?.path).toBe("/captures/capture/files/file/complete");
    expect(last?.body.parts).toHaveLength(2);
    expect(progress.at(-1)).toBe(1);
    // One report within 2 s, of the recording alone.
    expect(reports).toEqual([{ confirmedBytes: 4, bytesPerSecond: null, fraction: 4 / 5 }]);
  });
});
