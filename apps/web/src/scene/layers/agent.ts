import { createElement } from "react";
import { createRoot } from "react-dom/client";
import * as T from "three";
import { agentPhoto } from "./agentPhoto";
import { hidden, type Cutaway } from "../cutaway";
import { modelPrefix } from "../store";
import { AgentPanel, type Entry, type Item } from "./AgentPanel";
import type { Factory } from "./layer";

type Drawn = Item & { node: T.Group; abort?: AbortController };
const shell = "agent/shell";
const stages = new Set([shell, "agent/big", "agent/small", "agent/movers"]);

// Match the API's reserved publication IDs even on cached snapshots. Legacy
// shell and UUID rows may cite exactly the same keyframes as a reviewed model.
function committed(e: Entry) {
  return (
    e.id.startsWith(modelPrefix) &&
    e.id.length > modelPrefix.length &&
    stages.has(e.layer) &&
    e.provenance === "inferred" &&
    !!e.parts?.length
  );
}

function draw(e: Entry, cutaway?: Cutaway) {
  const group = new T.Group();
  group.name = e.id;
  for (const part of e.parts ?? []) {
    const [x, y, z] = part.size;
    const surface = new T.Mesh(
      new T.BoxGeometry(x, y, z),
      new T.MeshBasicMaterial({ color: part.color, side: T.DoubleSide }),
    );
    cutaway?.apply(surface.material);
    surface.position.fromArray(part.pose);
    surface.quaternion.fromArray(part.pose, 3);
    group.add(surface);
  }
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

export const agent: Factory = ({ renderer, camera, state, invalidate, read, preview, cutaway }) => {
  const group = new T.Group(),
    canvas = renderer.domElement;
  const host = canvas.parentElement;
  if (!host) throw Error("Missing stage");
  const panel = document.createElement("div");
  host.append(panel);
  const ui = createRoot(panel);
  const items = new Map<string, Drawn>();
  const highlight = new T.Box3Helper(new T.Box3(), 0x85baff);
  if (highlight.material instanceof T.Material) cutaway?.apply(highlight.material, true);
  const ray = new T.Raycaster();
  const start = new T.Vector2();
  let selected: string | undefined;
  let dirty = true;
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
    const hits = ray
      .intersectObjects(
        Array.from(items.values()).flatMap((v) =>
          v.node.children.filter((c) => c instanceof T.Mesh),
        ),
        false,
      )
      .filter(
        (hit) => !cutaway?.on || !cutaway.room || !hidden(hit.point, camera.position, cutaway.room),
      );
    const target =
      hits.find((h) => items.get(h.object.parent?.name ?? "")?.element.layer !== shell) ?? hits[0];
    select(target?.object.parent?.name);
  }
  canvas.addEventListener("pointerdown", pointer);
  canvas.addEventListener("click", pick);

  function add(element: Entry) {
    const row: Drawn = { element, node: draw(element, cutaway) };
    group.add(row.node);
    items.set(element.id, row);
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
          cutaway?.apply(surface.material);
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
    }
  }
  return {
    group,
    frame(ms) {
      const active = new Map(
        state
          .at(ms)
          .elements.filter(committed)
          .map((e) => [e.id, e]),
      );
      // The dimmed chip reflects the current belief even while this layer is off.
      host.dataset.agentEmpty = String(!active.size);
      panel.hidden = !group.visible;
      if (!group.visible) return;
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
          "data-agent-" + stage.slice("agent/".length),
          String(list.filter((x) => x.element.layer === stage).length),
        );
      }
      host.dataset.agentCommitted = String(list.length);
      ui.render(
        createElement(AgentPanel, {
          read,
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
      queueMicrotask(() => ui.unmount());
      panel.remove();
    },
  };
};
