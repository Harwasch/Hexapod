import { useEffect, useRef, useState, type ReactNode } from "react";
import { RotateCcw, Trash2 } from "lucide-react";

/** Modal confirm. The headline names the thing; the button says the action. */
export function Confirm({
  title,
  onConfirm,
  onClose,
}: {
  title: ReactNode;
  onConfirm: () => Promise<void>;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal?.();
    return () => dialog?.close?.();
  }, []);
  return (
    <dialog ref={ref} className="scene-confirm" onCancel={onClose} aria-label="Confirm delete">
      <h2>
        <Trash2 />
        {title}
      </h2>
      <footer>
        <button type="button" onClick={onClose} disabled={busy}>
          Cancel
        </button>
        <button
          type="button"
          className="danger"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setError("");
            onConfirm()
              .then(onClose)
              .catch((reason: unknown) => {
                setError(reason instanceof Error ? reason.message : "Failed");
                setBusy(false);
              });
          }}
        >
          <Trash2 />
          Delete
        </button>
      </footer>
      {error && <p role="alert">{error}</p>}
    </dialog>
  );
}

/** Transient Undo after a delete. */
export function Undo({ onUndo, onDone }: { onUndo: () => Promise<void>; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const timer = setTimeout(onDone, 10000);
    return () => clearTimeout(timer);
  }, [onDone]);
  return (
    <div className="scene-undo" role="status">
      Deleted
      <button
        disabled={busy}
        onClick={() => {
          setBusy(true);
          void onUndo()
            .then(onDone)
            .catch(() => setBusy(false));
        }}
      >
        <RotateCcw />
        Undo
      </button>
    </div>
  );
}
