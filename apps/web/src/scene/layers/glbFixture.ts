/**
 * Test fixture: a minimal binary glTF (GLB) of one triangle list, optionally textured
 * with an embedded JPEG, as the photo-mesh build publishes (contracts.md §5). Used by
 * the unit tests and the Real view e2e; nothing in the app imports it.
 */
export function glb(
  positions: number[],
  indices: number[],
  options: { uvs?: number[]; jpeg?: Uint8Array } = {},
): ArrayBuffer {
  const parts: Uint8Array[] = [];
  const views: { buffer: 0; byteOffset: number; byteLength: number }[] = [];
  let length = 0;
  const add = (bytes: Uint8Array) => {
    views.push({ buffer: 0, byteOffset: length, byteLength: bytes.byteLength });
    parts.push(bytes);
    length += bytes.byteLength;
    const pad = (4 - (length % 4)) % 4;
    if (pad) {
      parts.push(new Uint8Array(pad));
      length += pad;
    }
    return views.length - 1;
  };
  const bytes = (array: Float32Array | Uint32Array) => new Uint8Array(array.buffer.slice(0));
  const min = [0, 1, 2].map((k) => Math.min(...positions.filter((_, i) => i % 3 === k)));
  const max = [0, 1, 2].map((k) => Math.max(...positions.filter((_, i) => i % 3 === k)));
  const accessors: object[] = [
    {
      bufferView: add(bytes(new Float32Array(positions))),
      componentType: 5126,
      count: positions.length / 3,
      type: "VEC3",
      min,
      max,
    },
    {
      bufferView: add(bytes(new Uint32Array(indices))),
      componentType: 5125,
      count: indices.length,
      type: "SCALAR",
    },
  ];
  const attributes: Record<string, number> = { POSITION: 0 };
  const json: Record<string, unknown> = {
    asset: { version: "2.0" },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [{ mesh: 0 }],
  };
  const primitive: Record<string, unknown> = { attributes, indices: 1 };
  if (options.uvs) {
    accessors.push({
      bufferView: add(bytes(new Float32Array(options.uvs))),
      componentType: 5126,
      count: options.uvs.length / 2,
      type: "VEC2",
    });
    attributes.TEXCOORD_0 = 2;
  }
  if (options.jpeg) {
    json.images = [{ bufferView: add(options.jpeg), mimeType: "image/jpeg" }];
    json.textures = [{ source: 0 }];
    json.materials = [{ pbrMetallicRoughness: { baseColorTexture: { index: 0 } } }];
    primitive.material = 0;
  }
  json.meshes = [{ primitives: [primitive] }];
  json.accessors = accessors;
  json.bufferViews = views;
  json.buffers = [{ byteLength: length }];
  let text = JSON.stringify(json);
  while (text.length % 4) text += " ";
  const head = new TextEncoder().encode(text);
  const total = 12 + 8 + head.byteLength + 8 + length;
  const out = new Uint8Array(total);
  const view = new DataView(out.buffer);
  view.setUint32(0, 0x46546c67, true);
  view.setUint32(4, 2, true);
  view.setUint32(8, total, true);
  view.setUint32(12, head.byteLength, true);
  view.setUint32(16, 0x4e4f534a, true);
  out.set(head, 20);
  let at = 20 + head.byteLength;
  view.setUint32(at, length, true);
  view.setUint32(at + 4, 0x004e4942, true);
  at += 8;
  for (const part of parts) {
    out.set(part, at);
    at += part.byteLength;
  }
  return out.buffer;
}
