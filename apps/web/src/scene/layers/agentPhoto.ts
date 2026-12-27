import * as T from "three";

// Never allocate based on the compressed stream's expansion.
async function inflate(bytes: Uint8Array<ArrayBuffer>, size: number) {
  const source = new ReadableStream({
    start(controller) {
      controller.enqueue(bytes);
      controller.close();
    },
  });
  const reader = source.pipeThrough(new DecompressionStream("deflate")).getReader();
  const rgb = new Uint8Array(size);
  let offset = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (offset + value.length > size) {
      await reader.cancel();
      throw Error("Oversized texture");
    }
    rgb.set(value, offset);
    offset += value.length;
  }
  if (offset !== size) throw Error("Truncated texture");
  return rgb;
}

/** ATX1 stores the measured camera and the two editable triangle bits per depth cell. */
export async function agentPhoto(data: ArrayBuffer) {
  const view = new DataView(data);
  if (data.byteLength > 1_000_000 || view.getUint32(0) !== 0x41545831) throw Error("Invalid photo");
  const w = view.getUint16(4, true),
    h = view.getUint16(6, true);
  const width = view.getUint16(8, true),
    height = view.getUint16(10, true);
  const start = 100 + 2 * w * h,
    end = start + (w - 1) * (h - 1);
  if (
    w < 2 ||
    h < 2 ||
    w > 160 ||
    h > 120 ||
    !width ||
    !height ||
    width > 1920 ||
    height > 1920 ||
    width * height > 2073600 ||
    end >= data.byteLength
  )
    throw Error("Invalid photo dimensions");
  const camera = Array.from({ length: 11 }, (_, i) => view.getFloat64(12 + i * 8, true));
  const origin = new T.Vector3().fromArray(camera);
  const rotation = new T.Quaternion().fromArray(camera, 3);
  const fx = view.getFloat64(68, true),
    fy = view.getFloat64(76, true),
    cx = view.getFloat64(84, true),
    cy = view.getFloat64(92, true);
  if (
    !camera.every((v) => Number.isFinite(v) && Math.abs(v) <= 1e7) ||
    !rotation.length() ||
    fx < 1 ||
    fy < 1
  )
    throw Error("Invalid camera");
  rotation.normalize();
  const positions: number[] = [],
    uv: number[] = [],
    index: number[] = [];
  const vertex = new T.Vector3();
  const depth = (i: number) => view.getUint16(100 + 2 * i, true) / 1000;
  for (let i = 0; i < w * h; i++) {
    const u = ((i % w) + 0.5) / w,
      v = (Math.floor(i / w) + 0.5) / h;
    vertex
      .set((u * width - cx) / fx, (cy - v * height) / fy, -1)
      .multiplyScalar(depth(i))
      .applyQuaternion(rotation)
      .add(origin);
    positions.push(vertex.x, vertex.y, vertex.z);
    uv.push(u, v);
  }
  function face(a: number, b: number, c: number) {
    const near = Math.min(depth(a), depth(b), depth(c)),
      far = Math.max(depth(a), depth(b), depth(c));
    if (near < 0.15 || far > 10 || far - near >= 0.08 * near) throw Error("Invalid face depth");
    index.push(a, b, c);
  }
  for (let i = 0; i < end - start; i++) {
    const flags = view.getUint8(start + i);
    if (flags > 3) throw Error("Invalid face mask");
    const a = i + Math.floor(i / (w - 1));
    if (flags & 1) face(a, a + w, a + 1);
    if (flags & 2) face(a + 1, a + w, a + w + 1);
  }
  if (!index.length) throw Error("Empty patch");
  const rgb = await inflate(new Uint8Array(data, end), 3 * width * height);
  const pixels = new Uint8Array(4 * width * height);
  let offset = 0;
  for (const channel of rgb) {
    pixels[offset++] = channel;
    if (offset % 4 === 3) pixels[offset++] = 255;
  }
  const map = new T.DataTexture(pixels, width, height);
  map.colorSpace = T.SRGBColorSpace;
  map.minFilter = map.magFilter = T.LinearFilter;
  map.needsUpdate = true;
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("uv", new T.Float32BufferAttribute(uv, 2));
  geometry.setIndex(index);
  return new T.Mesh(geometry, new T.MeshBasicMaterial({ map, side: T.DoubleSide }));
}
