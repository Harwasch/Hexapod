import { useEffect, useRef, useState } from "react";
import { Check, CircleAlert, Plus, Smartphone, Upload, Video, X } from "lucide-react";
import { apiBase, browserCamera, sceneHeaders } from "./api";
import { Tapo } from "./Tapo";
import { PairCode } from "./Pairing";
import { PhoneCode } from "./PhoneCode";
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

/** The one code a phone scans here. `undefined` while asking whether browsers may scan. */
function Code({ id, offer, fallback }: { id: string; offer: Offer; fallback?: string }) {
  if (offer === undefined) return null;
  return offer ? (
    <PhoneCode id={id} thisDevice />
  ) : (
    <PairCode placeId={id} large fallback={fallback} />
  );
}

type Offer = { test: boolean } | null | undefined;

function useOffer(id: string, asked: boolean) {
  const [offer, setOffer] = useState<Offer>();
  useEffect(() => {
    if (!asked) return;
    const controller = new AbortController();
    void browserCamera(id, controller.signal).then((found) => {
      if (!controller.signal.aborted) setOffer(found);
    });
    return () => controller.abort();
  }, [asked, id]);
  return offer;
}

/** A place with nothing in it yet shows its code at once, where its sensors will be. */
export function FirstDevice({ id }: { id: string }) {
  return (
    <div className="first-device">
      <Code id={id} offer={useOffer(id, true)} />
    </div>
  );
}

export function AddDevice({
  id,
  paired,
  arriving = false,
  coded = false,
  camera = false,
  onOpen,
  more = false,
}: {
  id: string;
  paired: boolean;
  /** A sensor is sending now. */
  arriving?: boolean;
  /** The panel already shows the phone's code, so only cameras are added here. */
  coded?: boolean;
  camera?: boolean;
  onOpen?: () => void;
  more?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [picked, setKind] = useState<"Phone" | "Camera">("Phone");
  const kind = coded || camera ? "Camera" : picked;
  const offer = useOffer(id, open && kind === "Phone");
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (open) dialog.current?.showModal?.();
  }, [open]);
  function close() {
    setOpen(false);
    setKind("Phone");
  }
  // The phone that read the code is sending: show the place, not the code.
  const [sent, setSent] = useState(arriving);
  if (sent !== arriving) {
    setSent(arriving);
    if (arriving && kind === "Phone") setOpen(false);
  }
  return (
    <>
      <button
        className={camera || coded ? "add-device" : "scan primary"}
        data-more={more || undefined}
        onClick={() => {
          onOpen?.();
          setOpen(true);
        }}
        aria-haspopup="dialog"
      >
        {camera || coded ? (
          <>
            <Plus />
            Camera
          </>
        ) : (
          <>
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M3 8V4a1 1 0 0 1 1-1h4m8 0h4a1 1 0 0 1 1 1v4m0 8v4a1 1 0 0 1-1 1h-4m-8 0H4a1 1 0 0 1-1-1v-4M7 9l5-3 5 3v6l-5 3-5-3zM7 9l5 3 5-3m-5 3v6" />
            </svg>
            {more ? "Scan more" : "Scan"}
          </>
        )}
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
              {!coded && !camera && (
                <button aria-pressed={kind === "Phone"} onClick={() => setKind("Phone")}>
                  <Smartphone />
                  Phone
                  {offer?.test && <em className="test-mark">Test</em>}
                </button>
              )}
              <button aria-pressed={kind === "Camera"} onClick={() => setKind("Camera")}>
                <Video />
                Camera
              </button>
            </div>
            <button aria-label="Close" title="Close" onClick={close}>
              <X />
            </button>
          </div>
          {kind === "Phone" && <Code id={id} offer={offer} fallback="Unavailable" />}
          {kind === "Camera" && <Tapo id={id} paired={paired} />}
          {new URLSearchParams(location.search).get("dev") === "1" && <Observations id={id} />}
        </dialog>
      )}
    </>
  );
}
