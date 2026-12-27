import { createElement } from "react";
import { createRoot } from "react-dom/client";
import * as T from "three";
import { liveLabel, objectDelta } from "./objectPose";
import { agentPhoto } from "./agentPhoto";
import { hidden, type Cutaway } from "../cutaway";
import { modelPrefix } from "../store";
import { AgentPanel, type Entry, type Item } from "./AgentPanel";
import type { Factory } from "./layer";
import { isBrowserSession } from "../api";
import { fromMatrix, matrix, moved, turned, type Offset } from "../simulator/pose";
import { editor, offsetOf } from "../simulator/edits";
import { provide, triangles as flatten, type SimObject } from "../simulator/objects";
import { pickSpot, robotRun, type Vec3 } from "../simulator/robots";
import { robotStage } from "../simulator/robotStage";

type Drawn = Item & {
  node: T.Group;
  pending?: T.Group;
  live?: Entry;
  delta?: T.Matrix4;
  abort?: AbortController;
};
interface Override {
  offset?: Offset;
  hidden?: boolean;
  /** Element version the edit was made on; once saved, a newer row from the server replaces it. */
  on: number;
  saved?: boolean;
}
const TURN = Math.PI / 12;
const shell = "agent/shell";
const stages = new Set([shell, "agent/big", "agent/small", "agent/movers"]);

// Match the API's reserved publication IDs even on cached snapshots. Legacy
// shell and UUID rows may cite exactly the same keyframes as a reviewed model.
function committed(e: Entry) {
  return (
    e.id.startsWith(modelPrefix) &&
    e.id.length > modelPrefix.length &&
    stages.has(e.layer) &&
    (e.provenance === "inferred" || e.provenance === "edited") &&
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

export const agent: Factory = ({ renderer, camera, state, invalidate, preview, cutaway, read }) => {
  const group = new T.Group(),
    canvas = renderer.domElement;
  const host = canvas.parentElement;
  if (!host) throw Error("Missing stage");
  const stageEl: HTMLElement = host;
  const panel = document.createElement("div");
  host.append(panel);
  const ui = createRoot(panel);
  const items = new Map<string, Drawn>();
  const highlight = new T.Box3Helper(new T.Box3(), 0x85baff);
  if (highlight.material instanceof T.Material) cutaway?.apply(highlight.material, true);
  const ray = new T.Raycaster();
  const start = new T.Vector2();
  let ageTimer: ReturnType<typeof setTimeout> | undefined;
  let label: string | undefined;
  let selected: string | undefined;
  let dirty = true;
  let failed = false;
  // Sandbox first (Harrison, 2026-12-27): moves and hides are local until Save, which makes
  // them one new model version; undo walks local steps, then saved versions.
  const overrides = new Map<string, Override>();
  const steps: Map<string, Override>[] = [];
  const unsaved = () => Array.from(overrides.values()).filter((o) => !o.saved).length;
  function remember() {
    steps.push(new Map(Array.from(overrides, ([k, v]) => [k, { ...v }])));
    if (steps.length > 100) steps.shift();
  }
  const editable = () => !isBrowserSession() && !robotRun.getState().snapshot;
  const edits = editor(read);
  function select(key?: string) {
    selected = key;
    dirty = true;
    invalidate();
  }
  /** The edit in force for a row: the user's own, else the server's. */
  function current(row: Drawn) {
    const own = overrides.get(row.element.id);
    return {
      offset: own?.offset ?? offsetOf(row.element.offset),
      hidden: own?.hidden ?? Boolean(row.element.hidden),
    };
  }
  function place(row: Drawn) {
    const snapshot = robotRun.getState().snapshot;
    const start = snapshot?.objects.get(row.element.id);
    const { offset, hidden: gone } = start ?? current(row);
    const accepted = snapshot?.live?.has(row.element.id);
    row.node.matrixAutoUpdate = false;
    matrix(accepted && start?.liveOffset ? start.liveOffset : offset, row.node.matrix);
    if (!snapshot && row.delta && !overrides.has(row.element.id))
      row.node.matrix.premultiply(row.delta);
    row.node.matrixWorldNeedsUpdate = true;
    row.node.visible = !gone;
  }
  function edit(id: string, change: Omit<Override, "on">) {
    const row = items.get(id);
    if (!row || !editable()) return;
    const next = { ...overrides.get(id), ...change, on: row.element.version, saved: false };
    overrides.set(id, next);
    place(row);
    dirty = true;
    invalidate();
    return next;
  }
  async function save() {
    // One Save is one version, however many objects it holds.
    const batch = Array.from(overrides).flatMap(([id, own]) => {
      const row = items.get(id);
      if (own.saved || !row) return [];
      const { version, offset, hidden: gone } = row.element;
      return [
        {
          own,
          id,
          ...current(row),
          server: { version, offset: offsetOf(offset), hidden: Boolean(gone) },
        },
      ];
    });
    if (!batch.length) return;
    for (const { own, server } of batch) Object.assign(own, { saved: true, on: server.version });
    steps.length = 0;
    failed = false;
    dirty = true;
    invalidate();
    try {
      await edits.save(batch);
    } catch {
      // Still the person's edits: back to unsaved, so Save can be pressed again.
      for (const { own } of batch) own.saved = false;
      failed = true;
    }
    dirty = true;
    invalidate();
  }
  function discard() {
    for (const [id, own] of overrides) if (!own.saved) overrides.delete(id);
    failed = false;
    steps.length = 0;
    for (const row of items.values()) place(row);
    dirty = true;
    invalidate();
  }
  function centre(row: Drawn) {
    // Owner edits pivot around the saved model, never a camera estimate.
    const center = new T.Box3().setFromObject(row.node).getCenter(new T.Vector3());
    if (row.delta && !overrides.has(row.element.id))
      return center.applyMatrix4(row.delta.clone().invert());
    return center;
  }
  function turn(id: string, radians: number) {
    const row = items.get(id);
    if (!row) return;
    remember();
    edit(id, { offset: turned(current(row).offset, centre(row), radians) });
  }
  function hide(id: string, gone: boolean) {
    remember();
    edit(id, { hidden: gone });
    if (gone && selected === id) select();
  }
  async function undo() {
    const last = steps.pop();
    if (last) {
      overrides.clear();
      for (const [k, v] of last) overrides.set(k, v);
      for (const row of items.values()) place(row);
    } else {
      try {
        if (await edits.undo())
          for (const [id, own] of overrides) if (own.saved) overrides.delete(id);
        for (const row of items.values()) place(row);
      } catch {
        failed = true;
      }
    }
    dirty = true;
    invalidate();
  }
  function ndc(e: { clientX: number; clientY: number }) {
    const rect = canvas.getBoundingClientRect();
    return new T.Vector2(
      (2 * (e.clientX - rect.left)) / rect.width - 1,
      1 - (2 * (e.clientY - rect.top)) / rect.height,
    );
  }
  function hit(e: { clientX: number; clientY: number }) {
    ray.setFromCamera(ndc(e), camera);
    const hits = ray
      .intersectObjects(
        Array.from(items.values())
          .filter((v) => v.node.visible)
          .flatMap((v) => v.node.children.filter((c) => c instanceof T.Mesh))
          .concat(robots.room() ?? []),
        false,
      )
      .filter(
        (h) => !cutaway?.on || !cutaway.room || !hidden(h.point, camera.position, cutaway.room),
      );
    return (
      hits.find((h) => items.get(h.object.parent?.name ?? "")?.element.layer !== shell) ?? hits[0]
    );
  }
  // Dragging the selected object slides it over the horizontal plane it was grabbed at. It
  // listens in the capture phase on the stage, ahead of the orbit, and only claims the
  // gesture when it starts on the selected object.
  let drag: {
    id: string;
    plane: T.Plane;
    from: T.Vector3;
    base: Offset | null;
    pointerId: number;
    moved: boolean;
  } | null = null;
  // How far a press may wander and still be a tap: a finger wobbles more than a mouse.
  let slop = 5;
  const wandered = (e: MouseEvent) => start.distanceTo(new T.Vector2(e.clientX, e.clientY)) > slop;
  function pointer(e: PointerEvent) {
    start.set(e.clientX, e.clientY);
    slop = e.pointerType === "mouse" ? 5 : 12;
    if (!group.visible || !selected || !editable() || e.button !== 0) return;
    const target = hit(e);
    if (target?.object.parent?.name !== selected) return;
    const row = items.get(selected);
    if (!row || row.element.layer === shell) return;
    e.stopPropagation();
    e.preventDefault();
    remember();
    drag = {
      id: selected,
      plane: new T.Plane(new T.Vector3(0, 1, 0), -target.point.y),
      from: target.point.clone(),
      base: current(row).offset,
      pointerId: e.pointerId,
      moved: false,
    };
    stageEl.dataset.dragging = "true";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", drop);
    window.addEventListener("pointercancel", drop);
  }
  function move(e: PointerEvent) {
    if (drag?.pointerId !== e.pointerId) return;
    if (!drag.moved && !wandered(e)) return;
    drag.moved = true;
    ray.setFromCamera(ndc(e), camera);
    const at = ray.ray.intersectPlane(drag.plane, new T.Vector3());
    if (!at || at.distanceTo(camera.position) > 60) return;
    edit(drag.id, { offset: moved(drag.base, at.sub(drag.from).setY(0)) });
  }
  function drop(e: PointerEvent) {
    if (drag?.pointerId !== e.pointerId) return;
    const changed = drag.moved;
    drag = null;
    delete stageEl.dataset.dragging;
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", drop);
    window.removeEventListener("pointercancel", drop);
    if (!changed) steps.pop();
  }
  function pick(e: MouseEvent) {
    if (!group.parent || !group.visible || wandered(e)) return;
    const found = hit(e);
    if (robots.picking()) {
      if (found) {
        const forward = camera.getWorldDirection(new T.Vector3());
        pickSpot(
          found.point.toArray(),
          Math.atan2(-forward.z, forward.x),
          found.object.parent?.name,
        );
      }
      return;
    }
    select(found?.object.parent?.name);
  }
  /** A miss marker selects the object nearest it, so the person can move that object. */
  function nearest(at: Vec3) {
    const point = new T.Vector3(...at);
    let best: [string, number] | undefined;
    for (const [id, row] of items) {
      if (!row.node.visible || row.element.layer === shell) continue;
      const d = new T.Box3().setFromObject(row.node).distanceToPoint(point);
      if (!best || d < best[1]) best = [id, d];
    }
    if (best) select(best[0]);
  }
  const robots = robotStage(group, invalidate, nearest, cutaway, (bodies) => {
    // A run shows the objects where it has them; the sandbox itself is untouched.
    if (!bodies.length) {
      dirty = true;
      for (const row of items.values()) place(row);
      return;
    }
    for (const { id, pos, quat } of bodies) {
      const node = items.get(id)?.node;
      if (!node) continue;
      node.matrixAutoUpdate = false;
      matrix([...pos, ...quat], node.matrix);
      node.matrixWorldNeedsUpdate = true;
    }
  });
  function key(e: KeyboardEvent) {
    if (!group.visible || e.defaultPrevented) return;
    const field = e.target instanceof HTMLElement && e.target.closest("input, textarea, select");
    if (field) return;
    const mod = e.metaKey || e.ctrlKey;
    if (e.key === "Escape" && selected) select();
    else if (!editable()) return;
    else if (mod && e.key === "z") void undo();
    else if (mod && e.key === "s" && unsaved()) void save();
    else if (!selected || mod) return;
    else if (e.key === "r" || e.key === "R") turn(selected, e.shiftKey ? -TURN : TURN);
    else if (e.key === "h" || e.key === "Delete" || e.key === "Backspace") hide(selected, true);
    else return;
    e.preventDefault();
  }
  // Physics reads the sandbox (saved version + unsaved edits), never writes it.
  const shapes = new WeakMap<T.Object3D, ReturnType<typeof flatten>>();
  let clock = Infinity;
  const unprovide = provide(() => {
    // A second Run can start directly from playback. Read the latest scene
    // at the selected time without using the previous run's body matrices.
    reconcile(state.at(clock).elements);
    return Array.from(items.values(), (row): SimObject => {
      let shape = shapes.get(row.node);
      if (!shape) shapes.set(row.node, (shape = flatten(row.node)));
      const { offset, hidden: gone } = current(row);
      // Read once when the run starts. The displayed node may already be a playback pose.
      const liveOffset =
        row.delta && !overrides.has(row.element.id) && !gone
          ? fromMatrix(row.delta.clone().multiply(matrix(offset)))
          : undefined;
      return {
        id: row.element.id,
        offset,
        liveOffset,
        hidden: gone,
        version: row.element.version,
        ...shape,
      };
    });
  });
  host.addEventListener("pointerdown", pointer, { capture: true });
  canvas.addEventListener("click", pick);
  window.addEventListener("keydown", key);

  function add(element: Entry) {
    const row: Drawn = { element, node: draw(element, cutaway) };
    place(row);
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
          // The worker may have already built stand-ins from the envelope.
          // Reconcile the detailed mesh only outside playback or on a new Run.
          row.pending = new T.Group();
          row.pending.name = element.id;
          row.pending.add(surface);
          invalidate();
        })
        .catch(() => {
          /* Retain the versioned envelope while unavailable. */
        });
    }
  }
  function reconcile(elements: Entry[]) {
    const active = new Map(elements.filter(committed).map((e) => [e.id, e]));
    for (const [id, own] of overrides) {
      const row = active.get(id);
      if (!row || (own.saved && row.version > own.on)) overrides.delete(id);
    }
    for (const [id, item] of items) {
      if (active.get(id)?.version !== item.element.version) {
        item.abort?.abort();
        release(item.node);
        if (item.pending) release(item.pending);
        items.delete(id);
        dirty = true;
      }
    }
    const poses = new Map<string, Entry>(
      elements.flatMap((e) => (e.livePose ? [[modelPrefix + e.livePose.key, e] as const] : [])),
    );
    for (const [id, e] of active) {
      if (!items.has(id)) {
        add(e);
        dirty = true;
      }
      const row = items.get(id);
      if (!row) continue;
      if (row.pending) {
        release(row.node);
        row.node = row.pending;
        row.pending = undefined;
        group.add(row.node);
        place(row);
        dirty = true;
      }
      const live = poses.get(id);
      if (row.live !== live) {
        row.live = live;
        row.delta = objectDelta(e, live);
        if (!robotRun.getState().snapshot) place(row);
        dirty = true;
      }
    }
  }
  return {
    group,
    frame(ms) {
      clearTimeout(ageTimer);
      clock = ms;
      const elements = state.at(ms).elements;
      // The dimmed chip reflects the current belief even while this layer is off.
      host.dataset.agentEmpty = String(!elements.some(committed));
      panel.hidden = !group.visible;
      if (!group.visible) return;
      const snapshot = robotRun.getState().snapshot;
      if (!snapshot) reconcile(elements);
      const chosen = selected ? items.get(selected) : undefined;
      let nextLabel: string | undefined;
      if (snapshot) {
        if (selected && snapshot.objects.get(selected)?.liveOffset && snapshot.live)
          nextLabel = snapshot.live.has(selected)
            ? "Simulated · Live start"
            : "Simulated · Model position · Not live";
      } else if (chosen?.live && chosen.delta && !overrides.has(chosen.element.id)) {
        nextLabel = liveLabel(chosen.live, ms);
        if (nextLabel && !Number.isFinite(ms)) ageTimer = setTimeout(invalidate, 1000);
      }
      if (nextLabel !== label) {
        label = nextLabel;
        dirty = true;
      }
      if (!dirty) return;
      dirty = false;
      const list = Array.from(items.values());
      robots.building(list.some((row) => row.element.layer === shell));
      highlight.removeFromParent();
      if (chosen?.node.visible) {
        chosen.node.updateMatrixWorld(true);
        highlight.box.setFromObject(chosen.node).expandByScalar(0.035);
        group.add(highlight);
      }
      for (const stage of stages) {
        host.setAttribute(
          "data-agent-" + stage.slice("agent/".length),
          String(list.filter((x) => x.element.layer === stage).length),
        );
      }
      host.dataset.agentCommitted = String(list.length);
      const gone = list.filter((row) => current(row).hidden);
      host.dataset.simHidden = String(gone.length);
      host.dataset.simUnsaved = String(unsaved());
      ui.render(
        createElement(AgentPanel, {
          active: chosen,
          live: label,
          close: () => select(),
          editable: editable(),
          failed,
          hidden: gone.map((row) => row.element),
          turn: (radians: number) => selected && turn(selected, radians),
          hide: () => selected && hide(selected, true),
          show: (id: string) => hide(id, false),
          undo: () => void undo(),
          unsaved: unsaved(),
          save: () => void save(),
          discard,
        }),
      );
    },
    dispose() {
      clearTimeout(ageTimer);
      unprovide();
      robots.dispose();
      host.removeEventListener("pointerdown", pointer, { capture: true });
      canvas.removeEventListener("click", pick);
      window.removeEventListener("keydown", key);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", drop);
      window.removeEventListener("pointercancel", drop);
      items.forEach((item) => {
        item.abort?.abort();
        release(item.node);
        if (item.pending) release(item.pending);
      });
      items.clear();
      highlight.dispose();
      queueMicrotask(() => ui.unmount());
      panel.remove();
    },
  };
};
