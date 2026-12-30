import { useEffect, useRef, useState } from "react";
import { Group } from "three";
import { TransformControls } from "three/examples/jsm/controls/TransformControls.js";
import { camera } from "./layers/cameras";
import type { join, Sensor } from "./room";

type Session = ReturnType<typeof join>;

export function MountEditor({
  session,
  sensor,
  close,
  draft,
}: {
  session: Session;
  sensor: Sensor;
  close: () => void;
  draft: { current: number[] | null };
}) {
  const [initial] = useState(sensor);
  const [rotate, setRotate] = useState(false);
  const [changed, setChanged] = useState(() => !!draft.current);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const editor = useRef<TransformControls | null>(null);
  useEffect(() => {
    const { remove } = session.view.attach((context) => {
      const canvas = context.renderer.domElement;
      const marker = camera();
      const mount = marker.frustum;
      const cal = initial.calibration;
      if (draft.current) {
        mount.position.fromArray(draft.current);
        mount.quaternion.fromArray(draft.current, 3).normalize();
      } else if (cal?.registration === "registered" || cal?.method === "manual") {
        mount.position.fromArray(cal.pose);
        mount.quaternion.fromArray(cal.pose, 3).normalize();
      } else {
        mount.position.fromArray(session.view.centre());
        mount.quaternion.copy(context.camera.quaternion);
      }
      const controls = new TransformControls(context.camera, canvas);
      editor.current = controls;
      canvas.dataset.placing = initial.id;
      const group = new Group();
      group.add(mount, controls.getHelper());
      controls.setSize(0.85);
      controls.attach(mount);
      // The GPU fence can defer the first draw past the first pointer event.
      // Put the picker at the mount immediately, including for a centre drag.
      group.updateMatrixWorld(true);
      controls.addEventListener("change", context.invalidate);
      controls.addEventListener("objectChange", () => {
        draft.current = [...mount.position.toArray(), ...mount.quaternion.toArray()];
        setChanged(true);
      });
      return {
        group,
        dispose() {
          if (editor.current !== controls) return;
          editor.current = null;
          delete canvas.dataset.placing;
          controls.detach();
          controls.dispose();
          marker.dispose();
        },
      };
    });
    return remove;
  }, [initial, session, draft]);
  async function save() {
    const object = editor.current?.object;
    if (!object) return;
    setBusy(true);
    try {
      await session.placeCamera(initial, [
        ...object.position.toArray(),
        ...object.quaternion.toArray(),
      ]);
      close();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mount-editor">
      <p>
        {failed
          ? "Couldn’t save. Reopen to retry."
          : rotate
            ? "Drag a ring to rotate"
            : "Drag an arrow to move"}
      </p>
      <div>
        <button
          onClick={() => {
            editor.current?.setMode(rotate ? "translate" : "rotate");
            setRotate(!rotate);
          }}
        >
          {rotate ? "Move" : "Rotate"}
        </button>
        <button disabled={busy || !changed || failed} onClick={() => void save()}>
          Save pose
        </button>
        <button disabled={busy} onClick={close}>
          Cancel
        </button>
      </div>
    </div>
  );
}
