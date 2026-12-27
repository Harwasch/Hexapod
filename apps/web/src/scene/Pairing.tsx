import { useEffect, useRef, useState, type ReactNode } from "react";
import { Plus, QrCode, RotateCw, Smartphone } from "lucide-react";
import { Failed, Spinner } from "./Status";
import { clock, qrImage, kept, left, PAIRED, pairing, PairingError, type Pairing } from "./pairing";

/** The QR code a phone scans to stream into this place. `fallback` for operator places. */
export function PairCode({
  placeId,
  large = false,
  fallback = null,
}: {
  placeId: string;
  large?: boolean;
  fallback?: ReactNode;
}) {
  const [value, setValue] = useState<Pairing | undefined>(() => kept(placeId));
  const [state, setState] = useState<"idle" | "busy" | "failed" | "refused">("idle");
  const [now, setNow] = useState(() => Date.now());
  const seconds = value ? left(value, now) : 0;
  async function renew() {
    setState("busy");
    try {
      setValue(await pairing.renew(placeId));
      setNow(Date.now());
      setState("idle");
    } catch (error) {
      setState(error instanceof PairingError && error.status === 409 ? "refused" : "failed");
    }
  }
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current || value) return;
    asked.current = true;
    void renew();
    // Ask once per mount; renewal after expiry is the person's tap.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    const update = (event: Event) => {
      const next = (event as CustomEvent<Pairing>).detail;
      if (next.placeId !== placeId) return;
      setValue(next);
      setNow(Date.now());
      setState("idle");
    };
    window.addEventListener(PAIRED, update);
    return () => window.removeEventListener(PAIRED, update);
  }, [placeId]);
  useEffect(() => {
    if (!value) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [value]);
  if (state === "refused") return fallback;
  const live = !!value && seconds > 0;
  return (
    <section className={"pair-code" + (large ? " large" : "")} aria-label="Pair phone">
      {live ? (
        <img
          className="pair-qr"
          alt="Pairing QR code"
          data-testid="pair-qr"
          src={qrImage(value.qrSvg)}
        />
      ) : (
        <div className="pair-qr empty">
          <QrCode />
        </div>
      )}
      <div className="pair-meta">
        <Smartphone />
        <code data-testid="pair-code">{live ? value.code : "––––-––––"}</code>
        {live && <time data-testid="pair-left">{clock(seconds)}</time>}
        <button
          aria-label="New code"
          title="New code"
          disabled={state === "busy"}
          onClick={() => void renew()}
        >
          <RotateCw />
        </button>
      </div>
    </section>
  );
}

/** "+" on the index: name a new place, then open it. */
export function NewPlace() {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (open && dialog && !dialog.open) dialog.showModal?.();
  }, [open]);
  return (
    <>
      <button
        className="new-place"
        aria-label="New place"
        title="New place"
        onClick={() => setOpen(true)}
      >
        <Plus />
        <span>New place</span>
      </button>
      {open && (
        <dialog
          ref={ref}
          className="scene-confirm new-place-dialog"
          aria-label="New place"
          onCancel={() => setOpen(false)}
        >
          <form
            method="dialog"
            onSubmit={(event) => {
              event.preventDefault();
              const name = new FormData(event.currentTarget).get("name");
              if (typeof name !== "string" || !name.trim()) return;
              setBusy(true);
              setFailed(false);
              pairing
                .create(name.trim())
                .then((made) => {
                  location.hash = encodeURIComponent(made.placeId);
                })
                .catch(() => {
                  setBusy(false);
                  setFailed(true);
                });
            }}
          >
            <h2>New place</h2>
            <input
              aria-label="Name"
              name="name"
              defaultValue="New place"
              maxLength={160}
              autoComplete="off"
              onFocus={(event) => event.currentTarget.select()}
              required
            />
            {failed && <Failed>Not created</Failed>}
            <footer>
              <button type="button" onClick={() => setOpen(false)}>
                Cancel
              </button>
              <button type="submit" className="primary" disabled={busy}>
                {busy && <Spinner />}
                {failed ? "Retry" : "Create"}
              </button>
            </footer>
          </form>
        </dialog>
      )}
    </>
  );
}
