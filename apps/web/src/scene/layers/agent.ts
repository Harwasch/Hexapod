import { createElement } from "react";
import { createRoot } from "react-dom/client";
import * as T from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { agentPhoto } from "./agentPhoto";
import { provenance } from "../store";
import { AgentPanel, type Entry, type Instance, type Item } from "./AgentPanel";
import type { Factory } from "./layer";

type Drawn = Item & { node: T.Group; abort?: AbortController; status?: string };

// Binary artifacts are immutable v1 preview bytes. Resolve resources only
// inside the file, never relative to the operator's authenticated page.
export async function artifact(kind: string, bytes: ArrayBuffer) {
  const manager = new T.LoadingManager();
  manager.setURLModifier((url) => {
    if (!url.startsWith("blob:") && !url.startsWith("data:")) throw Error("External resource");
    return url;
  });
  if (kind === "glb" || kind === "gltf") {
    const { GLTFLoader } = await import("three/examples/jsm/loaders/GLTFLoader.js");
    return (
      await new GLTFLoader(manager).parseAsync(
        kind === "gltf" ? new TextDecoder().decode(bytes) : bytes,
        "",
      )
    ).scene;
  }
  const { USDLoader } = await import("three/examples/jsm/loaders/USDLoader.js");
  return new Promise<T.Group>((resolve, reject) => {
    new USDLoader(manager).parse(
      kind === "usda" ? new TextDecoder().decode(bytes) : bytes,
      "",
      resolve,
      reject,
    );
  });
}
const shell = "agent/shell";

// Recover local lengths from the v1 world bounds and the absolute rotation.
// At a singular rotation the proxy uses the world-aligned envelope.
function envelope(e: Entry) {
  const size = new T.Vector3().fromArray(e.bounds, 3).sub(new T.Vector3().fromArray(e.bounds));
  const rotation = new T.Quaternion().fromArray(e.pose, 3);
  const basis = new T.Matrix3().setFromMatrix4(
    new T.Matrix4().makeRotationFromQuaternion(rotation),
  );
  basis.elements = basis.elements.map(Math.abs) as typeof basis.elements;
  const local = size.clone().applyMatrix3(basis.invert());
  return Math.min(local.x, local.y, local.z) > 0
    ? { size: local, rotation }
    : { size, rotation: new T.Quaternion() };
}

function draw(item: Item) {
  const { element: e, instance } = item;
  const group = new T.Group();
  const isShell = e.layer === shell,
    opening = e.class === "opening";
  const edge = provenance[e.provenance];
  const proxy = e.provenance === "predicted";
  const shape = envelope(e);
  const reviewed = e.id.startsWith("agent:model:");
  const parts = e.parts?.length
    ? e.parts
    : instance?.parts.length
      ? instance.parts
      : [{ pose: e.pose, color: isShell ? 0xafc4d7 : 0x96aec6, size: shape.size.toArray() }];
  for (const p of parts) {
    const { x, y, z } = new T.Vector3().fromArray(p.size);
    let geometry: T.BufferGeometry;
    if (proxy && e.class === "plant")
      geometry = new T.CylinderGeometry(0.5, 0.5, 1, 20).scale(x, y, z);
    else if (proxy && e.class === "person")
      geometry = new T.CapsuleGeometry(0.5, Math.max(0, y / x - 1), 6, 16).scale(x, x, z);
    else if (instance)
      geometry = new RoundedBoxGeometry(x, y, z, 2, Math.min(0.042, Math.min(x, y, z) * 0.15));
    else geometry = new T.BoxGeometry(x, y, z);
    const surface = new T.Mesh(
      geometry,
      reviewed
        ? new T.MeshBasicMaterial({ color: p.color, side: T.DoubleSide })
        : new T.MeshStandardMaterial({
            color: p.color,
            roughness: 0.82,
            transparent: isShell || proxy,
            depthWrite: !isShell && !proxy,
            opacity: opening ? 0 : isShell ? (e.class === "floor" ? 0.33 : 0.18) : proxy ? 0.55 : 1,
          }),
    );
    surface.position.fromArray(p.pose);
    surface.quaternion.copy(
      instance || e.parts?.length ? new T.Quaternion().fromArray(p.pose, 3) : shape.rotation,
    );
    // Rounded bevels have no sharp edges. Keep the provenance colour
    // on a single footprint instead of outlining every bevel segment.
    if (instance || reviewed) {
      group.add(surface);
      continue;
    }
    const lines = new T.LineSegments(
      new T.EdgesGeometry(geometry, 16),
      new T.LineBasicMaterial({
        color: edge,
        transparent: true,
        opacity: isShell ? 0.42 : proxy ? 1 : 0.32,
        depthWrite: false,
      }),
    );
    surface.add(lines);
    group.add(surface);
  }
  if (instance) {
    // A rigid scene correction retains the immutable library evidence.
    group.position.fromArray(e.pose).sub(new T.Vector3().fromArray(instance.pose));
    const [w, h, d] = instance.size;
    const footprint = new T.LineLoop(
      new T.BufferGeometry().setFromPoints(
        (
          [
            [-1, -1],
            [1, -1],
            [1, 1],
            [-1, 1],
          ] as const
        ).map(([x, z]) => new T.Vector3(x * (w / 2 + 0.012), -h / 2 + 0.01, z * (d / 2 + 0.012))),
      ),
      new T.LineBasicMaterial({ color: edge, transparent: true, opacity: 0.78, depthWrite: false }),
    );
    footprint.position.fromArray(instance.pose);
    footprint.quaternion.fromArray(instance.pose, 3);
    group.add(footprint);
  }
  group.name = e.id;
  return group;
}

function release(node: T.Object3D) {
  node.removeFromParent();
  node.traverse((child) => {
    if (child instanceof T.Mesh || child instanceof T.Line) {
      const resource = child as
        T.Mesh<T.BufferGeometry, T.Material> | T.Line<T.BufferGeometry, T.Material>;
      resource.geometry.dispose();
      const materials: T.Material[] = Array.isArray(resource.material)
        ? resource.material
        : [resource.material];
      for (const material of materials) {
        for (const value of Object.values(material))
          if (value instanceof T.Texture) value.dispose();
        material.dispose();
      }
    }
  });
}

export function triangles(data: ArrayBuffer) {
  if (!data.byteLength || data.byteLength % 48) throw Error("Invalid model mesh");
  const reader = new DataView(data);
  const positions = new Float32Array((data.byteLength / 16) * 3);
  const colors = new Float32Array(positions.length);
  const tint = new T.Color();
  for (let offset = 0, i = 0; offset < data.byteLength; offset += 16, i += 3) {
    for (let axis = 0; axis < 3; axis++) {
      const value = reader.getFloat32(offset + axis * 4, true);
      if (!Number.isFinite(value)) throw Error("Invalid vertex");
      positions[i + axis] = value;
    }
    tint
      .setRGB(
        reader.getUint8(offset + 12) / 255,
        reader.getUint8(offset + 13) / 255,
        reader.getUint8(offset + 14) / 255,
        T.SRGBColorSpace,
      )
      .toArray(colors, i);
  }
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.BufferAttribute(positions, 3));
  geometry.setAttribute("color", new T.BufferAttribute(colors, 3));
  return new T.Mesh(geometry, new T.MeshBasicMaterial({ vertexColors: true, side: T.DoubleSide }));
}

export const agent: Factory = ({ renderer, camera, state, invalidate, read, preview }) => {
  const group = new T.Group(),
    canvas = renderer.domElement;
  const host = canvas.parentElement;
  if (!host) throw Error("Missing stage");
  const panel = document.createElement("div");
  host.append(panel);
  const ui = createRoot(panel);
  const items = new Map<string, Drawn>();
  const highlight = new T.Box3Helper(new T.Box3(), 0x85baff);
  const ray = new T.Raycaster();
  const start = new T.Vector2();
  let selected: string | undefined;
  let dirty = true;
  const stages = ["shell", "big", "small", "movers"];
  const firstSeen = new Map<string, number>();
  let wake = 0;
  function select(key?: string) {
    selected = key;
    dirty = true;
    invalidate();
  }
  function pointer(e: PointerEvent) {
    start.set(e.clientX, e.clientY);
  }
  function pick(e: MouseEvent) {
    if (
      !group.parent ||
      !group.visible ||
      start.distanceTo(new T.Vector2(e.clientX, e.clientY)) > 5
    )
      return;
    const rect = canvas.getBoundingClientRect();
    ray.setFromCamera(
      new T.Vector2(
        (2 * (e.clientX - rect.left)) / rect.width - 1,
        1 - (2 * (e.clientY - rect.top)) / rect.height,
      ),
      camera,
    );
    const hits = ray.intersectObjects(
      Array.from(items.values()).flatMap((v) => v.node.children.filter((c) => c instanceof T.Mesh)),
      false,
    );
    const target =
      hits.find((h) => items.get(h.object.parent?.name ?? "")?.element.layer !== shell) ?? hits[0];
    select(target?.object.parent?.name);
  }
  canvas.addEventListener("pointerdown", pointer);
  canvas.addEventListener("click", pick);

  function add(element: Entry) {
    const binary =
      element.layer === "agent" &&
      ["glb", "gltf", "usd", "usda", "usdc", "usdz"].includes(element.class);
    const row: Drawn = { element, node: binary ? new T.Group() : draw({ element }) };
    group.add(row.node);
    items.set(element.id, row);
    if (binary) {
      const abort = new AbortController();
      row.abort = abort;
      row.status = "Loading model…";
      row.node.name = element.id;
      row.node.position.fromArray(element.pose);
      row.node.quaternion.fromArray(element.pose, 3).normalize();
      void preview(element.version, abort.signal)
        .then((bytes) => artifact(element.class, bytes))
        .then((model) => {
          if (abort.signal.aborted) {
            release(model);
            return;
          }
          row.node.add(model);
          delete row.status;
        })
        .catch(() => {
          row.status = "Model unavailable";
        })
        .finally(() => {
          if (!abort.signal.aborted) {
            dirty = true;
            invalidate();
          }
        });
      return;
    }
    const ref = element.evidenceRefs[0];
    if (ref === "agent/triangles-v1" || ref === "agent/photo-v1") {
      row.abort = new AbortController();
      void preview(element.version, row.abort.signal)
        .then(async (data) => {
          if (items.get(element.id) !== row) return;
          const surface = ref === "agent/photo-v1" ? await agentPhoto(data) : triangles(data);
          if (items.get(element.id) !== row) {
            release(surface);
            return;
          }
          release(row.node);
          row.node = new T.Group();
          row.node.name = element.id;
          row.node.add(surface);
          group.add(row.node);
          dirty = true;
          invalidate();
        })
        .catch(() => {
          /* Retain the versioned envelope while unavailable. */
        });
      return;
    }
    if (!ref || !/^library\/instances\/\d+\/[\da-f-]{36}$/.test(ref)) return;
    void read<Instance>("/" + ref)
      .then((instance) => {
        if (items.get(element.id) !== row || "agent:" + instance.id !== element.id) return;
        release(row.node);
        row.instance = instance;
        row.node = draw(row);
        group.add(row.node);
        dirty = true;
        invalidate();
      })
      .catch(() => {
        /* Keep the envelope if the evidence server is offline. */
      });
  }
  return {
    group,
    frame(ms) {
      panel.hidden = !group.visible;
      if (!group.visible) return;
      const active = new Map(
        state
          .at(ms)
          .elements.filter((e) => e.layer === "agent" || e.layer.startsWith("agent/"))
          .map((e) => [e.id, e]),
      );
      // Snapshot recovery can deliver every phase in one frame. Reveal each
      // phase in order, keeping the scene clock authoritative for removals.
      const now = performance.now();
      function refreshAt(time: number) {
        if (!wake)
          wake = window.setTimeout(
            () => {
              wake = 0;
              invalidate();
            },
            time - now + 1,
          );
      }
      let from = now;
      for (const stage of stages) {
        const rows = Array.from(active.values()).filter((e) => e.layer === "agent/" + stage);
        if (!rows.length) continue;
        const start = firstSeen.get(stage) ?? from;
        firstSeen.set(stage, start);
        if (now < start) {
          for (const row of rows) active.delete(row.id);
          refreshAt(start);
        } else if (stage !== "shell" && now < start + 450) {
          // Show the actual predicted version even if a commit reached
          // the store between draws. Never invent a proxy on reload.
          for (const row of rows) {
            const prediction = state.store
              .getState()
              .elements.findLast(
                (old) =>
                  old.id === row.id && old.version < row.version && old.provenance === "predicted",
              );
            if (prediction) active.set(row.id, prediction);
          }
          refreshAt(start + 450);
        }
        from = Math.max(now, start + 650);
      }
      for (const [id, item] of items) {
        if (active.get(id)?.version !== item.element.version) {
          item.abort?.abort();
          release(item.node);
          items.delete(id);
          dirty = true;
        }
      }
      for (const [id, e] of active) {
        if (!items.has(id)) {
          add(e);
          dirty = true;
        }
      }
      if (!dirty) return;
      dirty = false;
      const list = Array.from(items.values());
      const current = selected ? items.get(selected) : undefined;
      highlight.removeFromParent();
      if (current) {
        highlight.box.setFromObject(current.node).expandByScalar(0.035);
        group.add(highlight);
      }
      for (const stage of stages) {
        host.setAttribute(
          "data-agent-" + stage,
          String(list.filter((x) => x.element.layer === "agent/" + stage).length),
        );
      }
      host.dataset.agentCommitted = String(
        list.filter((x) => x.instance ?? x.element.id.startsWith("agent:model:")).length,
      );
      host.dataset.agentProxies = String(
        list.filter((x) => x.element.provenance === "predicted").length,
      );
      const model = list.find((item) => item.element.layer === "agent");
      host.dataset.agentModel = String(model && !model.status ? model.element.version : 0);
      const status = !list.length ? "No agent model yet" : model?.status;
      ui.render(
        createElement(AgentPanel, {
          read,
          status,
          items: list,
          active: current,
          close: () => select(),
        }),
      );
    },
    dispose() {
      canvas.removeEventListener("pointerdown", pointer);
      canvas.removeEventListener("click", pick);
      items.forEach((item) => {
        item.abort?.abort();
        release(item.node);
      });
      items.clear();
      highlight.dispose();
      window.clearTimeout(wake);
      queueMicrotask(() => ui.unmount());
      panel.remove();
    },
  };
};
