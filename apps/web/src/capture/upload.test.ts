import { beforeEach, describe, expect, it, vi } from "vitest";

import { matrix, recordingName, SEED_FORMAT, seedFile, uploadRecording } from "./upload";

const { post, sent } = vi.hoisted(() => ({ post: vi.fn(), sent: [] as string[] }));
vi.mock("@/api/client", () => ({
  api: { POST: post },
  unwrap: async (p: Promise<{ data: unknown }>) => (await p).data,
}));
vi.mock("@/api/uploads", () => ({
  uploadCaptureFile: ({ file }: { file: File }) => {
    sent.push(file.name);
    return Promise.resolve();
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

describe("upload order", () => {
  beforeEach(() => {
    sent.length = 0;
    post.mockResolvedValue({ data: { id: "capture" } });
  });

  it("sends the recording last, because its arrival starts the build", async () => {
    await uploadRecording({
      placeId: "place",
      sensorId: "sensor",
      recording: new Blob(["video"], { type: "video/webm" }),
      startedAt: 0,
      duration: 12.5,
      seeds: [{ t: 0, c2w: matrix([0, 0, 0, 0, 0, 0, 1]), k: [1, 1, 0.5, 0.5] }],
      width: 1280,
      height: 720,
      onProgress: () => undefined,
    });
    expect(sent).toEqual(["seed-poses.json", "recording.webm"]);
    const [, options] = post.mock.calls[0] as [string, { body: { metadata: unknown } }];
    expect(options.body.metadata).toMatchObject({ sceneId: "place", durationS: 12.5 });
  });
});
