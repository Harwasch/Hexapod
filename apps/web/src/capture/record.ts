/** The full-quality recording kept for the finished build, beside the live stream.
 *
 * The live stream is small (1280 px, 15 fps); the build wants every pixel the camera
 * gives, so the recorder takes the camera's own track when it can. With WebXR the
 * camera belongs to the AR session, and the published canvas is what is recorded.
 */
const TYPES = ["video/mp4;codecs=avc1", "video/webm;codecs=vp9", "video/webm", "video/mp4"];
const BITRATE = 16_000_000;

export function recordingType(
  supported: (type: string) => boolean = (type) => MediaRecorder.isTypeSupported(type),
) {
  return TYPES.find((type) => supported(type)) ?? "";
}

export class Recorder {
  private readonly chunks: Blob[] = [];
  readonly startedAt = Date.now();
  private constructor(private readonly recorder: MediaRecorder) {
    recorder.ondataavailable = (event) => {
      if (event.data.size) this.chunks.push(event.data);
    };
  }

  static start(stream: MediaStream): Recorder | null {
    if (typeof MediaRecorder === "undefined") return null;
    try {
      const mimeType = recordingType();
      const recorder = new MediaRecorder(stream, {
        ...(mimeType ? { mimeType } : {}),
        videoBitsPerSecond: BITRATE,
      });
      const r = new Recorder(recorder);
      recorder.start(1000);
      return r;
    } catch {
      return null;
    }
  }

  /** Seconds since it began. */
  elapsed(): number {
    return (Date.now() - this.startedAt) / 1000;
  }

  stop(): Promise<Blob> {
    return new Promise((resolve) => {
      const done = () => resolve(new Blob(this.chunks, { type: this.recorder.mimeType }));
      if (this.recorder.state === "inactive") return done();
      this.recorder.onstop = done;
      this.recorder.stop();
    });
  }
}
