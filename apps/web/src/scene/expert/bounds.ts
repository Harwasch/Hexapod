import * as T from "three";
import { CEILING_BAND, fit, type Room, type Surface } from "../cutaway";
import type { Layer } from "../layers/layer";
export function roomBounds(onSurface?: (surfaces: Surface[]) => void) {
  let measured: number[] | undefined;
  let room: Room | null = null;
  return (active: { Photo: Layer; Mesh: Layer }) => {
    // A finished scan may only have the textured GLB, including UVs. Its
    // triangles are measured surfaces, unlike the fallback photo depth grids.
    const model = active.Photo.group.children.find((child) => child.name === "mesh-lod");
    const group = active.Photo.group.visible && model?.children.length ? model : active.Mesh.group;
    // A replacement anchor or LOD has a new node even when the count is unchanged.
    const previous = measured;
    if (
      previous?.length === group.children.length &&
      group.children.every((child, i) => previous[i] === child.id)
    )
      return room;
    measured = group.children.map((child) => child.id);
    const box = new T.Box3();
    const surfaces: Surface[] = [];
    group.updateWorldMatrix(true, true);
    group.traverse((node) => {
      if (!(node instanceof T.Mesh) || !node.userData.pick) return;
      const geometry = node.geometry as T.BufferGeometry;
      // Only the fallback keyframe depth grids carry photo UVs. Their noisy
      // depth must not fabricate room planes or alter the inferred floor.
      if (group !== model && geometry.hasAttribute("uv")) return;
      if (!geometry.boundingBox) geometry.computeBoundingBox();
      if (geometry.boundingBox)
        box.union(geometry.boundingBox.clone().applyMatrix4(node.matrixWorld));
      surfaces.push({
        position: geometry.getAttribute("position"),
        index: geometry.index?.array,
        matrix: node.matrixWorld,
      });
    });
    onSurface?.(surfaces);
    room = box.isEmpty() ? null : fit(surfaces, box);
    // A built scan can end at an open wall. A lower downward plane
    // (the underside of a desk, for example) is not the roof.
    if (group === model && room?.ceiling != null && room.ceiling < box.max.y - CEILING_BAND)
      room.ceiling = null;
    return room;
  };
}
