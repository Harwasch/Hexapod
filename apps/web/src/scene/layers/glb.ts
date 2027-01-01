import * as T from "three";
import type { Object3D } from "three";
import { MeshoptDecoder } from "three/examples/jsm/libs/meshopt_decoder.module.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import type { KTX2Loader } from "three/examples/jsm/loaders/KTX2Loader.js";
import { handheld } from "../gpuMemory";

/**
 * Finished models (GLB) as the scan view and the place cards read them.
 *
 * Pictures are always decoded with `createImageBitmap`. GLTFLoader picks by user agent, and
 * takes every iPhone browser that isn't Safari (no "Version/") for an old one: it then uses an
 * <img>, which a worker doesn't have, so the cards came out white.
 */
interface Picture {
  width: number;
  height: number;
}
export interface Contents {
  pictures: Picture[];
  /** Vertices and indices. */
  geometry: number;
}
interface Box {
  bufferView?: number;
  byteOffset?: number;
  byteLength?: number;
}

/** A page whose size can't be read counts as the largest the builds make. */
const UNKNOWN = { width: 8192, height: 8192 };
/** Below this a room's walls turn to mush: the coarse model looks as good. */
const SMALLEST = 2048;

/** Width and height from a JPEG's or PNG's header, without decoding it. */
export function pictureSize(b: Uint8Array): Picture {
  const at = new DataView(b.buffer, b.byteOffset, b.byteLength);
  if (b.length > 24 && at.getUint32(0) === 0x89504e47)
    return { width: at.getUint32(16), height: at.getUint32(20) };
  if (b.length > 4 && at.getUint16(0) === 0xffd8) {
    for (let i = 2; i + 9 < b.length;) {
      const marker = b[i + 1] ?? 0;
      if (b[i] !== 0xff) break;
      if (marker === 0xff) {
        i++;
        continue;
      }
      // Start of frame: every C0 to CF except the Huffman, arithmetic and reserved tables.
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker))
        return { width: at.getUint16(i + 7), height: at.getUint16(i + 5) };
      i += 2 + at.getUint16(i + 2);
    }
  }
  return UNKNOWN;
}

/** What a GLB holds, from its headers alone. */
export function contents(data: ArrayBuffer): Contents {
  const at = new DataView(data);
  const head = at.getUint32(12, true);
  const json = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 20, head))) as {
    images?: Box[];
    bufferViews?: Box[];
  };
  const start = 20 + head + 8;
  let geometry = data.byteLength - start;
  const pictures = (json.images ?? []).map((image) => {
    const view = json.bufferViews?.[image.bufferView ?? -1];
    if (!view) return UNKNOWN;
    geometry -= view.byteLength ?? 0;
    return pictureSize(new Uint8Array(data, start + (view.byteOffset ?? 0), view.byteLength));
  });
  return { pictures, geometry };
}

const shrunk = ({ width, height }: Picture, side: number) => {
  const scale = Math.min(1, side / Math.max(width, height));
  return { width: Math.round(width * scale), height: Math.round(height * scale) };
};

/** Bytes a model keeps once drawn with pages of at most `side`: its decoded pictures, the
 * same on the GPU with mipmaps, and its geometry twice. */
export function kept({ pictures, geometry }: Contents, side: number) {
  let bytes = geometry * 2;
  for (const p of pictures) {
    const { width, height } = shrunk(p, side);
    bytes += width * height * 4 * (1 + 4 / 3);
  }
  return bytes;
}

/** The largest page size that fits in `room` bytes, or null when even the smallest doesn't.
 * Pages are decoded one at a time, each at its full size first, beside the file itself. */
export function pageSide(model: Contents, file: number, room: number): number | null {
  const largest = Math.max(0, ...model.pictures.map((p) => p.width * p.height * 4));
  for (const side of [8192, 4096, SMALLEST])
    if (kept(model, side) + largest + file <= room) return side;
  return null;
}

/** One picture at a time, no larger than `side`. */
class Pictures extends T.ImageBitmapLoader {
  private turn: Promise<unknown> = Promise.resolve();
  constructor(private side: number) {
    super();
  }
  override load(
    url: string,
    onLoad?: (data: ImageBitmap) => void,
    _progress?: (event: ProgressEvent) => void,
    onError?: (error: unknown) => void,
  ) {
    this.turn = this.turn.then(async () => {
      try {
        const blob = await (await fetch(url)).blob();
        const size = pictureSize(new Uint8Array(await blob.slice(0, 1 << 18).arrayBuffer()));
        const options: ImageBitmapOptions = {
          premultiplyAlpha: "none",
          colorSpaceConversion: "none",
        };
        if (size !== UNKNOWN && Math.max(size.width, size.height) > this.side) {
          const { width, height } = shrunk(size, this.side);
          Object.assign(options, { resizeWidth: width, resizeHeight: height });
        }
        onLoad?.(await createImageBitmap(blob, options));
      } catch (error) {
        onError?.(error);
      }
    });
  }
}

/** Reads a GLB. A picture that can't be decoded is an error, never a white model. */
export async function readGlb(
  data: ArrayBuffer,
  side = Infinity,
  prepare?: (loader: GLTFLoader) => void,
): Promise<Object3D> {
  const loader = new GLTFLoader();
  loader.setMeshoptDecoder(MeshoptDecoder);
  prepare?.(loader);
  let failed = false;
  loader.register((parser) => {
    const pictures = new Pictures(side);
    const load = pictures.load.bind(pictures);
    pictures.load = (url, onLoad, progress, onError) => {
      load(url, onLoad, progress, (error) => {
        failed = true;
        onError?.(error);
      });
    };
    (parser as unknown as { textureLoader: T.Loader }).textureLoader = pictures;
    return { name: "pictures" };
  });
  const { scene } = await loader.parseAsync(data, "");
  if (failed) throw Error("Model picture unavailable");
  return scene;
}

/** One transcoder (a pool of workers) per canvas: it is set up for what that GPU takes. */
/** Pictures unpacked at once. Each worker keeps its own memory, which a phone is short of. */
function workers() {
  if (handheld()) return 2;
  return Math.min(6, Math.max(2, (navigator.hardwareConcurrency || 4) - 1));
}
const transcoders = new WeakMap<T.WebGLRenderer, Promise<KTX2Loader>>();
function transcoder(renderer: T.WebGLRenderer) {
  let made = transcoders.get(renderer);
  if (!made) {
    made = (async () => {
      const [{ KTX2Loader }, { default: script }, { default: wasm }] = await Promise.all([
        import("three/examples/jsm/loaders/KTX2Loader.js"),
        import("three/examples/jsm/libs/basis/basis_transcoder.js?url"),
        import("three/examples/jsm/libs/basis/basis_transcoder.wasm?url"),
      ]);
      const manager = new T.LoadingManager();
      // The loader asks for two fixed names; the build gives both files hashed ones.
      manager.setURLModifier((url) =>
        url.endsWith("basis_transcoder.js")
          ? script
          : url.endsWith("basis_transcoder.wasm")
            ? wasm
            : url,
      );
      return new KTX2Loader(manager).setWorkerLimit(workers()).detectSupport(renderer);
    })();
    made.catch(() => transcoders.delete(renderer));
    transcoders.set(renderer, made);
  }
  return made;
}
export function closeTranscoder(renderer: T.WebGLRenderer) {
  void transcoders
    .get(renderer)
    ?.then((loader) => loader.dispose())
    .catch(() => undefined);
  transcoders.delete(renderer);
}

/** Reads one detail block: meshopt geometry, KTX2 or JPEG pictures. */
export async function readBlockGlb(data: ArrayBuffer, renderer: T.WebGLRenderer) {
  const at = new DataView(data);
  const head = new TextDecoder().decode(new Uint8Array(data, 20, at.getUint32(12, true)));
  const ktx2 = head.includes("KHR_texture_basisu") ? await transcoder(renderer) : undefined;
  return readGlb(data, Infinity, (loader) => {
    if (ktx2) loader.setKTX2Loader(ktx2);
  });
}
