// Mean absolute difference on a mean-centred 8-bit grey image.
const CHANGE_THRESHOLD = 6;

export function thumbnail(rgba: Uint8ClampedArray) {
  const grey = new Float32Array(rgba.length / 4);
  let sum = 0;
  for (let i = 0; i < grey.length; i++) {
    const p = i * 4;
    const value = 0.299 * (rgba[p] ?? 0) + 0.587 * (rgba[p + 1] ?? 0) + 0.114 * (rgba[p + 2] ?? 0);
    grey[i] = value;
    sum += value;
  }
  return grey.map((v) => v - sum / grey.length);
}

export function changed(a: Float32Array, b: Float32Array) {
  let difference = 0;
  for (let i = 0; i < a.length; i++) difference += Math.abs((a[i] ?? 0) - (b[i] ?? 0));
  return difference / a.length >= CHANGE_THRESHOLD;
}

export function changes(videos: ReadonlyMap<string, HTMLVideoElement>) {
  const canvas = document.createElement("canvas");
  canvas.width = 32;
  canvas.height = 18;
  const baseline = new Map<string, Float32Array>();
  let previous = new Set<string>();
  let sampled = -Infinity;
  let latest = new Map<string, Float32Array>();

  function sample() {
    if (performance.now() - sampled < 1000) return;
    sampled = performance.now();
    latest = new Map();
    for (const [id, video] of videos) {
      if (video.readyState < 2 || !video.videoWidth) continue;
      try {
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        if (!ctx) continue;
        ctx.imageSmoothingQuality = "high";
        ctx.drawImage(video, 0, 0, 32, 18);
        latest.set(id, thumbnail(ctx.getImageData(0, 0, 32, 18).data));
      } catch {
        // A detached or unreadable stream is not a change.
      }
    }
  }

  return {
    reset() {
      sample();
      baseline.clear();
      for (const [id, frame] of latest) baseline.set(id, frame);
      previous.clear();
    },
    check() {
      const before = sampled;
      sample();
      if (before === sampled) return false;
      const current = new Set<string>();
      for (const [id, frame] of latest) {
        const original = baseline.get(id);
        if (!original) baseline.set(id, frame);
        else if (changed(original, frame)) current.add(id);
      }
      const persistent = [...current].some((id) => previous.has(id));
      previous = current;
      return persistent;
    },
  };
}
