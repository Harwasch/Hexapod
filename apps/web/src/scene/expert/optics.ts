import * as T from "three";

export const axes = {
  Top: new T.Vector3(0, 1, 0),
  Front: new T.Vector3(0, 0, 1),
  Side: new T.Vector3(1, 0, 0),
};
export type Axis = keyof typeof axes;

/** Match the perspective view's scale at the orbit target. */
export function flatCamera(
  camera: T.PerspectiveCamera,
  distance: number,
  flat = new T.OrthographicCamera(),
) {
  const y = distance * Math.tan(T.MathUtils.degToRad(camera.getEffectiveFOV() / 2));
  const x = y * camera.aspect;
  Object.assign(flat, {
    left: -x,
    right: x,
    bottom: -y,
    top: y,
    near: camera.near,
    far: camera.far,
  });
  flat.position.copy(camera.position);
  flat.quaternion.copy(camera.quaternion);
  flat.updateProjectionMatrix();
  flat.updateMatrixWorld();
  return flat;
}

/** Only for the duration of this draw. Layers can change their own fades every frame. */
export function fade(root: T.Object3D, factor: number) {
  const saved = new Map<T.Material, () => void>();
  root.traverseVisible((node) => {
    if (!(
      node instanceof T.Mesh ||
      node instanceof T.Line ||
      node instanceof T.Sprite ||
      node instanceof T.Points
    ))
      return;
    const source = node.material as T.Material | T.Material[];
    const materials = Array.isArray(source) ? source : [source];
    for (const material of materials) {
      if (saved.has(material)) continue;
      const { opacity, transparent, depthWrite } = material;
      const uniform =
        material instanceof T.ShaderMaterial ? material.uniforms.layerOpacity : undefined;
      saved.set(material, () => {
        Object.assign(material, { opacity, transparent, depthWrite });
        if (uniform) uniform.value = 1;
      });
      material.opacity = opacity * factor;
      material.transparent = true;
      material.depthWrite = false;
      if (uniform) uniform.value = factor;
    }
  });
  return () => saved.forEach((restore) => restore());
}
