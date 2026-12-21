import * as T from "three";

/** Height above the floor that cut walls keep, like a dollhouse skirting. */
export const SKIRT = 0.12;
/** Horizontal surfaces this close below the ceiling count as ceiling. */
export const CEILING_BAND = 0.35;

/**
 * The rule the shader applies, in plain code for tests. A surface is hidden
 * when it is above the skirt and either a ceiling, or a wall on the camera's
 * side of the orbit target that faces the camera's horizontal direction.
 * Normals come from screen derivatives, so face winding does not matter.
 */
export function hidden(
  point: T.Vector3,
  normal: T.Vector3 | null,
  eye: T.Vector3,
  target: T.Vector3,
  floor: number,
  ceiling: number,
) {
  if (point.y <= floor + SKIRT) return false;
  const view = new T.Vector2(eye.x - target.x, eye.z - target.z);
  const length = view.length();
  const near =
    length > 1e-3 &&
    new T.Vector2(point.x - target.x, point.z - target.z).dot(view) / length > -0.25;
  if (!normal) return point.y > ceiling - CEILING_BAND || near;
  const level = Math.abs(normal.y) > 0.7;
  if (level) return point.y > ceiling - CEILING_BAND;
  const facing = length > 1e-3 && Math.abs(normal.x * view.x + normal.z * view.y) / length > 0.45;
  return near && facing && Math.abs(normal.y) < 0.6;
}

const fragment = (lines: boolean) => `
uniform float cutOn;
uniform vec3 cutEye;
uniform vec3 cutTarget;
uniform float cutFloor;
uniform float cutCeiling;
varying vec3 vCutWorld;
void main() {
  ${lines ? "" : "vec3 cutNormal = normalize(cross(dFdx(vCutWorld), dFdy(vCutWorld)));"}
  if (cutOn > 0.5 && vCutWorld.y > cutFloor + ${SKIRT.toFixed(3)}) {
    vec2 cutView = cutEye.xz - cutTarget.xz;
    float cutLength = length(cutView);
    bool cutNear = cutLength > 0.001 && dot(vCutWorld.xz - cutTarget.xz, cutView) / cutLength > -0.25;
    ${
      lines
        ? `if (vCutWorld.y > cutCeiling - ${CEILING_BAND.toFixed(3)} || cutNear) discard;`
        : `if (abs(cutNormal.y) > 0.7) {
      if (vCutWorld.y > cutCeiling - ${CEILING_BAND.toFixed(3)}) discard;
    } else if (cutNear && abs(cutNormal.y) < 0.6 && cutLength > 0.001 &&
               abs(dot(cutNormal.xz, cutView)) / cutLength > 0.45) discard;`
    }
  }
`;

/** One set of uniforms shared by every reconstruction material. */
export function cutaway() {
  const uniforms = {
    cutOn: { value: 0 },
    cutEye: { value: new T.Vector3() },
    cutTarget: { value: new T.Vector3() },
    cutFloor: { value: -1e6 },
    cutCeiling: { value: 1e6 },
  };
  return {
    uniforms,
    get on() {
      return uniforms.cutOn.value > 0.5;
    },
    apply(material: T.Material, lines = false) {
      material.onBeforeCompile = (shader) => {
        Object.assign(shader.uniforms, uniforms);
        shader.vertexShader = shader.vertexShader
          .replace("void main() {", "varying vec3 vCutWorld;\nvoid main() {")
          .replace(
            "#include <project_vertex>",
            "#include <project_vertex>\nvCutWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;",
          );
        shader.fragmentShader = shader.fragmentShader.replace("void main() {", fragment(lines));
      };
      material.customProgramCacheKey = () => (lines ? "cutaway-lines" : "cutaway");
    },
    update(on: boolean, eye: T.Vector3, target: T.Vector3, floor: number, ceiling: number) {
      uniforms.cutOn.value = on ? 1 : 0;
      uniforms.cutEye.value.copy(eye);
      uniforms.cutTarget.value.copy(target);
      uniforms.cutFloor.value = floor;
      uniforms.cutCeiling.value = ceiling;
    },
  };
}
export type Cutaway = ReturnType<typeof cutaway>;
