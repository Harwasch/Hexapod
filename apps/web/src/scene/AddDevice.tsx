import { useEffect, useRef, useState } from "react";
import { Check, CircleAlert, Globe, Plus, Smartphone, Upload, Video, X } from "lucide-react";
import { apiBase, browserCamera, sceneHeaders } from "./api";
import { BrowserCamera } from "./BrowserCamera";
import { Tapo } from "./Tapo";
import { PairCode } from "./Pairing";
function Observations({ id }: { id: string }) {
  const [status, setStatus] = useState<"" | "busy" | "done" | "failed">("");
  async function upload(file: File) {
    setStatus("busy");
    try {
      if (file.size > 3_000_000) throw Error();
      const payload: unknown = JSON.parse(await file.text());
      const response = await fetch(
        apiBase + "/places/" + encodeURIComponent(id) + "/observations",
        {
          method: "POST",
          headers: { "Content-Type": "application/json", ...sceneHeaders() },
          body: JSON.stringify(payload),
        },
      );
      if (!response.ok) throw Error();
      setStatus("done");
    } catch {
      setStatus("failed");
    }
  }
  return (
    <>
      <label>
        <Upload />
        Observations
        <input
          type="file"
          accept=".json"
          disabled={status === "busy"}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            if (file) void upload(file);
            event.currentTarget.value = "";
          }}
        />
      </label>
      <span role="status" aria-label={status || undefined}>
        {status === "done" ? <Check /> : status === "failed" ? <CircleAlert /> : null}
      </span>
    </>
  );
}

export function AddDevice({ id, paired }: { id: string; paired: boolean }) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<"Phone" | "Camera" | "Browser">();
  const [offer, setOffer] = useState<{ test: boolean } | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!open) return;
    dialog.current?.showModal?.();
    const controller = new AbortController();
    void browserCamera(id, controller.signal).then((found) => {
      if (!controller.signal.aborted) setOffer(found);
    });
    return () => controller.abort();
  }, [open, id]);
  function close() {
    setOpen(false);
    setKind(undefined);
  }
  return (
    <>
      <button className="add-device" onClick={() => setOpen(true)}>
        <Plus />
        Device
      </button>
      {open && (
        <dialog
          className="scene-confirm add-visit"
          aria-label="Add device"
          ref={dialog}
          onCancel={close}
        >
          <div className="device-head">
            <div className="segments">
              <button aria-pressed={kind === "Phone"} onClick={() => setKind("Phone")}>
                <Smartphone />
                Phone
              </button>
              <button aria-pressed={kind === "Camera"} onClick={() => setKind("Camera")}>
                <Video />
                Camera
              </button>
              {offer && (
                <button aria-pressed={kind === "Browser"} onClick={() => setKind("Browser")}>
                  <Globe />
                  Browser
                  {offer.test && <em className="test-mark">Test</em>}
                </button>
              )}
            </div>
            <button aria-label="Close" title="Close" onClick={close}>
              <X />
            </button>
          </div>
          {kind === "Phone" && <PairCode placeId={id} large fallback="Unavailable" />}
          {kind === "Browser" && <BrowserCamera id={id} />}
          {kind === "Camera" && <Tapo id={id} paired={paired} />}
          {new URLSearchParams(location.search).get("dev") === "1" && <Observations id={id} />}
        </dialog>
      )}
    </>
  );
}
