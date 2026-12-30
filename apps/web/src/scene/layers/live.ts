import * as T from "three";
import { provenance, type Element, type Event } from "../store";
import { compound, release } from "./tiles";
import { liveProjection } from "./liveProjection";
import { movingCameras } from "./cameras";
import type { Factory } from "./layer";

function figure(person: boolean) {
  const group = new T.Group();
  const body = new T.Group();
  const material = new T.MeshStandardMaterial({ roughness: 0.66 });
  const accent = new T.MeshBasicMaterial({ side: T.DoubleSide });
  const limbs: T.Group[] = [];
  function ball(x: number, y: number, z: number, w: number, h: number, d: number) {
    const node = new T.Mesh(new T.SphereGeometry(1, 20, 12), material);
    node.scale.set(w, h, d);
    node.position.set(x, y, z);
    body.add(node);
    return node;
  }
  function limb(x: number, y: number, z: number, r: number, length: number) {
    const pivot = new T.Group();
    pivot.position.set(x, y, z);
    const capsule = new T.Mesh(new T.CapsuleGeometry(r, length - 2 * r, 6, 12), material);
    capsule.position.y = -length / 2;
    pivot.add(capsule);
    body.add(pivot);
    limbs.push(pivot);
  }
  if (person) {
    ball(0, 1.63, 0, 0.136, 0.164, 0.142);
    ball(0, 1.15, 0, 0.22, 0.395, 0.144);
    for (const side of [-1, 1]) {
      limb(side * 0.104, 0.9, 0, 0.085, 0.85);
      limb(side * 0.236, 1.39, 0, 0.063, 0.63);
    }
  } else {
    ball(0, 0.28, 0, 0.147, 0.154, 0.327);
    ball(0, 0.451, 0.272, 0.139, 0.137, 0.133);
    ball(0, 0.422, 0.39, 0.087, 0.068, 0.092);
    for (const side of [-1, 1]) {
      ball(side * 0.112, 0.538, 0.228, 0.052, 0.109, 0.047).rotation.z = -side * 0.31;
      for (const end of [-1, 1]) limb(side * 0.09, 0.253, end * 0.189, 0.043, 0.218);
    }
    ball(0, 0.367, -0.33, 0.038, 0.174, 0.038).rotation.x = -0.58;
  }
  const radius = person ? 0.38 : 0.46;
  const ring = new T.Mesh(new T.RingGeometry(radius - 0.025, radius, 64), accent);
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.052;
  const shade = new T.Mesh(
    new T.CircleGeometry(radius, 48),
    new T.MeshBasicMaterial({
      color: 0x191b1b,
      transparent: true,
      opacity: 0.26,
      depthWrite: false,
    }),
  );
  shade.rotation.x = -Math.PI / 2;
  shade.position.y = 0.048;
  group.add(ring, shade, body);
  let previous = 0;
  let distance = 0;
  return {
    group,
    update(e: Element, opacity?: number) {
      if (opacity !== undefined) {
        material.transparent = accent.transparent = true;
        material.opacity = accent.opacity = opacity;
        shade.material.opacity = 0.26 * opacity;
      }
      const next = new T.Vector3().fromArray(e.pose);
      const step = group.position.distanceTo(next);
      const stamp = Date.parse(e.createdAt);
      if (stamp !== previous) {
        if (opacity === undefined && previous && step > 0.01 && step < 0.7) {
          const dx = next.x - group.position.x,
            dz = next.z - group.position.z;
          body.rotation.y = Math.atan2(dx, dz) + (stamp < previous ? Math.PI : 0);
          distance += step;
        }
        previous = stamp;
      }
      const gait = Math.sin(distance * (person ? 5 : 11));
      limbs.forEach(
        (leg, index) => (leg.rotation.x = (index === 0 || index === 3 ? 1 : -1) * gait * 0.34),
      );
      group.position.copy(next);
      material.color.set(provenance[e.provenance]);
      accent.color.set(provenance[e.provenance]);
    },
  };
}

function moved(event: Event, e: Element) {
  const previous = event.payload.previous as Element | undefined;
  const group = previous?.parts
    ? compound({ parts: previous.parts, provenance: "inferred" }, true)
    : new T.Group();
  if (previous?.pose) {
    const from = new T.Vector3().fromArray(previous.pose).setY(0.09);
    const to = new T.Vector3().fromArray(e.pose).setY(0.09);
    const path = new T.Line(
      new T.BufferGeometry().setFromPoints([from, to]),
      new T.LineDashedMaterial({ color: provenance.inferred, dashSize: 0.09, gapSize: 0.06 }),
    );
    path.computeLineDistances();
    group.add(path);
  }
  const circle = new T.Mesh(
    new T.RingGeometry(0.733, 0.77, 72),
    new T.MeshBasicMaterial({ color: provenance.inferred, side: T.DoubleSide }),
  );
  circle.rotation.x = -Math.PI / 2;
  circle.position.fromArray(e.pose).setY(0.06);
  group.add(circle);
  return group;
}

export const live: Factory = (context) => {
  const { state } = context;
  const moving = movingCameras(context);
  const projection = liveProjection(context);
  const group = new T.Group();
  group.add(moving.group, projection.group);
  const figures = new Map<string, ReturnType<typeof figure>>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  group.addEventListener("removed", () => clearTimeout(timer));
  const changes = new Map<string, { version: number; group: T.Group }>();
  return {
    group,
    video: projection.video,
    project: projection.project,
    packet(id, p, color) {
      moving.packet?.(id, p, color);
    },
    leave(id) {
      moving.leave?.(id);
    },
    frame(ms) {
      clearTimeout(timer);
      let redraw = Infinity;
      moving.group.visible = context.poseGuides ?? true;
      moving.frame?.(ms);
      Object.assign(group.userData, moving.group.userData);
      const { elements, events } = state.at(ms);
      const active = new Set<string>();
      const movedIds = new Set<string>();
      for (const e of elements) {
        if (e.layer === "live" && (e.class === "person" || e.class === "pet")) {
          // Single-camera fixes have no path. Age from observation time, including on seek.
          let opacity;
          if (e.id.startsWith("seen-")) {
            const age = ms - Date.parse(e.createdAt);
            if (age >= 60000) continue;
            opacity = age < 4000 ? 1 : 0.45;
            redraw = Math.min(redraw, (age < 4000 ? 4000 : 60000) - age);
          }
          let item = figures.get(e.id);
          if (!item) {
            item = figure(e.class === "person");
            figures.set(e.id, item);
            group.add(item.group);
          }
          item.update(e, opacity);
          active.add(e.id);
        }
        if (e.layer !== "tiles") continue;
        const event = events.findLast((x) => x.kind === "moved" && x.elementRefs.includes(e.id));
        if (!event) continue;
        movedIds.add(e.id);
        const old = changes.get(e.id);
        if (old?.version === event.version) continue;
        if (old) release(old.group);
        const ghost = moved(event, e);
        group.add(ghost);
        changes.set(e.id, { group: ghost, version: event.version });
      }
      for (const [id, item] of figures)
        if (!active.has(id)) {
          release(item.group);
          figures.delete(id);
        }
      for (const [id, item] of changes)
        if (!movedIds.has(id)) {
          release(item.group);
          changes.delete(id);
        }
      const watching = () => group.visible && !state.store.getState().review;
      if (redraw < Infinity && watching())
        timer = setTimeout(() => {
          if (watching()) context.invalidate();
        }, redraw);
      group.userData.moved = changes.size;
    },
    dispose() {
      clearTimeout(timer);
      projection.dispose();
      moving.group.removeFromParent();
      void moving.dispose?.();
      release(group);
    },
  };
};
