import {
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { CircleAlert, LoaderCircle, WifiOff, X } from "lucide-react";
import { Actions, type Action } from "./actions";
import { EmailVerification } from "./EmailVerification";
import { CodeRequired, MailFailure, Refused } from "./api";

function network(listener: () => void) {
  window.addEventListener("online", listener);
  window.addEventListener("offline", listener);
  return () => {
    window.removeEventListener("online", listener);
    window.removeEventListener("offline", listener);
  };
}
function Dialog({
  children,
  close,
  confirm = false,
}: {
  children: ReactNode;
  close?: () => void;
  confirm?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    dialog?.querySelector<HTMLElement>("#tv-question")?.focus();
    return () => dialog?.close();
  }, []);
  return createPortal(
    <dialog
      ref={ref}
      className={"tv-account " + (confirm ? "tv-confirm" : "tv-page")}
      role={confirm ? "alertdialog" : undefined}
      aria-labelledby={confirm ? "tv-question" : "tv-heading"}
      onCancel={(e) => {
        e.preventDefault();
        close?.();
      }}
    >
      {children}
    </dialog>,
    document.body,
  );
}

export function State({ state, retry }: { state: string; retry?: () => void }) {
  const Icon = state === "Offline" ? WifiOff : state === "Loading" ? LoaderCircle : CircleAlert;
  return (
    <div className="tv-state" role={state === "Loading" ? "status" : "alert"}>
      <Icon aria-hidden />
      {state}
      {retry && (
        <button className="tv-main" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  );
}

/** Remount by resource key. A late response can only complete its own load. */
export function Load<T>({
  read,
  children,
}: {
  read: () => Promise<T>;
  children: (data: T) => ReactNode;
}) {
  const [result, set] = useState<{ data: T } | { error: true }>();
  const [attempt, retry] = useState(0);
  const start = useEffectEvent(read);
  useEffect(() => {
    let active = true;
    void start().then(
      (data) => {
        if (active) set({ data });
      },
      () => {
        if (active) set({ error: true });
      },
    );
    return () => {
      active = false;
    };
  }, [attempt]);
  if (!result) return <State state="Loading" />;
  if ("error" in result)
    return (
      <State
        state="Unavailable"
        retry={() => {
          set(undefined);
          retry(attempt + 1);
        }}
      />
    );
  return children(result.data);
}

export function Page({
  children,
  close,
  heading,
  back,
  settings = false,
}: {
  children: (revision: number) => ReactNode;
  close?: () => void;
  heading: string;
  back?: () => void;
  settings?: boolean;
}) {
  const online = useSyncExternalStore(network, () => navigator.onLine);
  const [finish, setFinish] = useState<Action["finish"]>();
  const [confirm, setConfirm] = useState<Action & { challenge?: CodeRequired }>();
  const [signIn, offer] = useState<() => void>();
  const [status, setStatus] = useState("");
  const [failed, setFailed] = useState(false);
  const [revision, refresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const active = useRef(false);
  const page = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  useLayoutEffect(() => {
    page.current?.querySelector("h1")?.focus();
  }, [heading, revision, online]);
  useEffect(() => {
    const cancel = () => setConfirm(undefined);
    window.addEventListener("offline", cancel);
    return () => window.removeEventListener("offline", cancel);
  }, []);
  function execute(action: Action) {
    if (running.current || !navigator.onLine) return;
    running.current = true;
    setBusy(true);
    setConfirm(undefined);
    setFailed(false);
    setStatus("Saving");
    void Promise.resolve()
      .then(action.run)
      .then((result) => {
        if (result && typeof result === "object" && "delivery" in result) {
          if (result.delivery === "unconfigured") action.success = "Shared · Email off";
          if (result.delivery === "unknown") action.success = "Shared · Email unconfirmed";
        }
      })
      .then(() => {
        if (!active.current) return;
        setStatus(action.success ?? "");
        if (action.finish) setFinish(() => action.finish);
        else if (action.after) action.after();
        else refresh((n) => n + 1);
      })
      .catch((error: unknown) => {
        if (!active.current) return;
        if (import.meta.env.VITE_ORGANIZATIONS === "true") {
          if (error instanceof CodeRequired) {
            setConfirm({ ...action, challenge: error });
            setStatus("");
            return;
          }
          if (error instanceof Refused && error.code === "shared_organization") {
            setFailed(true);
            setStatus("Choose a new Owner or delete the team");
            return;
          }
          if (error instanceof Refused && error.code === "verify_email") {
            setFailed(true);
            setStatus("Verify your email address first");
            return;
          }
        }
        const stale = error instanceof Refused && [401, 403, 404, 409].includes(error.status);
        if (error instanceof Refused && [401, 403].includes(error.status) && action.signIn) {
          offer(() => action.signIn);
          setStatus("Sign in again");
          setFailed(true);
          refresh((n) => n + 1);
          return;
        }
        setFailed(true);
        setStatus(
          error instanceof Refused && error.status === 429
            ? "Limit reached"
            : stale
              ? "No longer available"
              : "Couldn’t complete",
        );
        if (error instanceof MailFailure) setStatus(error.notice);
        if (stale) refresh((n) => n + 1);
      })
      .finally(() => {
        running.current = false;
        setBusy(false);
      });
  }
  return (
    <Dialog close={busy ? undefined : close}>
      <div ref={page} className="tv-frame">
        <div className="tv-top">
          {back ? (
            <button onClick={back} className="tv-back" disabled={busy}>
              ← Account
            </button>
          ) : null}
          <span>Teloverse</span>
          {close && (
            <button onClick={close} disabled={busy} aria-label="Close">
              <X aria-hidden />
            </button>
          )}
        </div>
        <div className={settings ? "tv-content tv-settings" : "tv-content"}>
          <h1 id="tv-heading" tabIndex={-1}>
            {heading}
          </h1>
          <div className="tv-notice" role={failed ? "alert" : "status"}>
            {status}
            {signIn && online && <button onClick={signIn}>Sign in</button>}
          </div>
          <Actions.Provider
            value={(action) => {
              offer(undefined);
              setStatus("");
              setFailed(false);
              if (action.confirm) setConfirm(action);
              else execute(action);
            }}
          >
            <div className="tv-body" inert={busy}>
              {finish ? null : online ? children(revision) : <State state="Offline" />}
            </div>
          </Actions.Provider>
        </div>
      </div>
      {finish && (
        <Dialog confirm>
          {finish(() => {
            setFinish(undefined);
            refresh((n) => n + 1);
          })}
        </Dialog>
      )}
      {import.meta.env.VITE_ORGANIZATIONS === "true" && confirm?.challenge ? (
        <Dialog confirm close={() => setConfirm(undefined)}>
          <EmailVerification
            verify={confirm.challenge.verify}
            back={() => setConfirm(undefined)}
            done={() => execute(confirm)}
          />
        </Dialog>
      ) : (
        confirm &&
        online && (
          <Dialog confirm close={() => setConfirm(undefined)}>
            <h2 id="tv-question" tabIndex={-1}>
              {confirm.confirm}
            </h2>
            {confirm.impact && (
              <ul>
                {confirm.impact.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            )}
            <div className="tv-actions">
              <button onClick={() => setConfirm(undefined)}>Cancel</button>
              <button onClick={() => execute(confirm)}>{confirm.label ?? "Confirm"}</button>
            </div>
          </Dialog>
        )
      )}
    </Dialog>
  );
}
export function Form({
  children,
  submit,
}: {
  children: ReactNode;
  submit: (data: FormData) => void;
}) {
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit(new FormData(e.currentTarget));
      }}
    >
      {children}
    </form>
  );
}
export function Name({ value, label = "Name" }: { value?: string; label?: string }) {
  return (
    <label>
      {label}
      <input name="name" required maxLength={100} pattern=".*\S.*" defaultValue={value} />
    </label>
  );
}
export function Email() {
  return (
    <label>
      Email
      <input required name="email" type="email" autoComplete="off" maxLength={320} />
    </label>
  );
}
export function Toggle({ label, on, change }: { label: string; on: boolean; change: () => void }) {
  return (
    <button className="tv-toggle" type="button" role="switch" aria-checked={on} onClick={change}>
      {label}
      <span />
    </button>
  );
}
