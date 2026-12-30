import { AccountFrame } from "./AccountFrame";
import { GuestMenu } from "./PlaceMenu";
import { useCallback, useEffect, useRef, useState } from "react";
import { Check, CloudOff, Focus, Map, LoaderCircle, Smartphone, X } from "lucide-react";
import { join, type Sensor } from "./room";
import { accountHeaders, SceneError, type Failure } from "./api";
import { eye, framing } from "./framing";
import { claimGuest, forgetGuest, guestUsable, keepGuest, type Guest } from "./guest";
import { useScanTrace } from "./ScanTrace";
import { fractionOf, phaseOf, label, progressWord, type ScanProgress } from "./progress";
import { useScanProgress } from "./useScanProgress";
import { PhoneCode } from "./PhoneCode";
import { SignIn } from "./SignIn";
import { Busy } from "./Status";
import type { Snapshot } from "./store";
import { defaults, show } from "./views";
import { HOME } from "./home";
import "./scene.css";
import "./index.css";
import "./guest.css";

type Room = ReturnType<typeof join>;

/** The recording going up from this phone, when it is the one that scanned. */
export interface Sending {
  /** Share stored, 1 when done, below 0 when it stopped. */
  fraction: number;
  /** The recording phone can know its poses before the upload is assigned a sensor. */
  poses?: number[][];
  /** Resolves once everything is stored, trying again if it had stopped. */
  finish: () => Promise<void>;
}

const SWAY_MS = 90_000;

const signedIn = () => "Authorization" in accountHeaders();
const placeUrl = (id: string) => "/scene.html#" + encodeURIComponent(id);

function refused(reason: unknown): string {
  return reason instanceof SceneError && reason.status === 429
    ? "Your account is full. Delete a place to save this one."
    : "Couldn't save. Try again.";
}

/** What is happening to the scan now, in words: going up, then each step of its build. */
function Doing({ sending, build }: { sending: Sending; build: ScanProgress | null }) {
  if (sending.fraction < 0)
    return (
      <button
        className="guest-doing"
        aria-label="Try upload again"
        onClick={() => void sending.finish().catch(() => undefined)}
      >
        <CloudOff aria-hidden />
        Retry
      </button>
    );
  const up = sending.fraction < 1;
  if (!up && (!build || build.step === "uploading"))
    return (
      <span className="guest-doing" role="status">
        <Check aria-hidden />
        Uploaded
      </span>
    );
  const job = up ? null : build;
  const fraction = job ? fractionOf(job) : sending.fraction > 0 ? sending.fraction : null;
  const words = label(job ?? { step: "uploading", fraction, failedStep: null });
  const pct = fraction === null ? undefined : Math.floor(fraction * 100);
  return (
    <span
      className="guest-doing"
      role={pct === undefined ? "status" : "progressbar"}
      aria-valuenow={pct}
      aria-label={job?.step === "failed" ? undefined : words}
      aria-description={job?.step === "failed" ? words : undefined}
      title={job?.error ?? words}
    >
      {job ? progressWord(job) : "Uploading"}
      {fraction !== null && (
        <span className="scan-meter" aria-hidden>
          <i style={{ transform: `scaleX(${fraction})` }} />
        </span>
      )}
    </span>
  );
}

/** A scan as it stands, full screen, and the one thing to do next: save it.
 *
 * Shown to a visitor on the phone that scanned (over its last picture until the 3D arrives)
 * and on the computer showing the code. `guest` null is someone's own place, right after
 * their scan: there is nothing to save, only to open.
 */
export default function GuestView({
  initial,
  guest,
  still,
  sending,
  onFailure,
}: {
  initial: Snapshot;
  guest: Guest | null;
  still?: string | undefined;
  sending?: Sending | undefined;
  onFailure: (failure: Failure) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState<Room | null>(null);
  const [sensors, setSensors] = useState<Sensor[]>([]);
  const [scene, setScene] = useState(initial.scene);
  const [shown, setShown] = useState(false);
  const [step, setStep] = useState<"look" | "sign" | "saving">(
    guest?.save && signedIn() ? "saving" : "look",
  );
  const [error, setError] = useState("");
  const id = initial.scene.id;
  const scanned = still !== undefined;
  const [walls, setWalls] = useState(false);
  const wallsAction = walls ? "Hide walls" : "Show walls";
  const [code, setCode] = useState(!scanned && !initial.scene.version && !initial.scene.stoppedAt);

  useEffect(() => {
    if (!host.current) return;
    const session = join(
      host.current,
      initial,
      (_name, list, _state, head) => {
        setScene(head);
        setSensors(list);
        // One photo laid on its depth is already something to look at.
        setShown(
          session.state.store
            .getState()
            .elements.some((e) => e.layer === "photo" || e.layer === "mesh"),
        );
      },
      onFailure,
    );
    setRoom(session);
    session.view.grid(false);
    session.view.cutaway(true);
    show(session, defaults);
    return () => session.dispose();
  }, [initial, onFailure]);

  // Hold the whole scan in view and sway round it, until someone takes hold of it.
  const [held, setHeld] = useState(false);
  useEffect(() => {
    const box = host.current;
    if (!room || !shown || held || !box) return;
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const started = performance.now();
    let view = null as ReturnType<typeof framing>;
    let read = -Infinity;
    let frame = 0;
    const step = (now: number) => {
      if (now - read > 1000) {
        read = now;
        const aspect = box.clientWidth / box.clientHeight;
        const found = framing(room.state.store.getState().elements, aspect);
        if (found) {
          // Match the place view's margins. On wide screens reserve the bottom for actions.
          found.distance *= aspect < 1 ? 1.25 : 1.32;
          if (aspect >= 1) found.target[1] -= found.distance * 0.08;
        }
        // Ease to a scan that is still growing rather than jump.
        view =
          !still && view && found
            ? {
                target: found.target.map(
                  (v, i) => v * 0.3 + (view?.target[i] ?? v) * 0.7,
                ) as typeof found.target,
                distance: found.distance * 0.3 + view.distance * 0.7,
                azimuth: view.azimuth,
              }
            : found;
      }
      const turn = still ? 0.35 : 0.6 * Math.sin((now - started) / 3500 + 0.6);
      if (view) room.view.look(eye(view, turn), view.target);
      // Not for ever: every frame costs a phone's battery.
      if (now - started < SWAY_MS) frame = requestAnimationFrame(step);
    };
    const resize = () => {
      // A turn of the phone changes the field of view immediately, even after the sway ends.
      cancelAnimationFrame(frame);
      read = -Infinity;
      view = null;
      frame = requestAnimationFrame(step);
    };
    window.addEventListener("resize", resize);
    frame = requestAnimationFrame(step);
    return () => {
      window.removeEventListener("resize", resize);
      cancelAnimationFrame(frame);
    };
  }, [room, shown, held]);

  const arriving = sensors.some((s) => s.fresh);
  // The phone found its way here: the code has done its work.
  const joined = sensors.length > 0;
  const showCode = code && !joined && !scene.stoppedAt;

  // This scan's own build, not one an earlier scan of the place had.
  const [opened] = useState(() => Date.now());
  const { progress } = useScanProgress(id, scene.scanId, !guest && sending?.fraction === 1);
  const build = progress && Date.parse(progress.updatedAt) >= opened ? progress : null;

  const sendingNow = !!sending && sending.fraction >= 0 && sending.fraction < 1;
  useScanTrace(
    room,
    build ? scene.scanId : null,
    build ? phaseOf(build) : sendingNow ? "Uploading" : null,
    build ? fractionOf(build) : sendingNow && sending.fraction > 0 ? sending.fraction : null,
    sendingNow ? sending.poses : undefined,
  );
  const finish = sending?.finish;
  const save = useCallback(async () => {
    if (!guest) return;
    setStep("saving");
    setError("");
    try {
      await finish?.();
      await claimGuest(guest);
    } catch (reason) {
      const code = reason instanceof SceneError ? reason.status : 0;
      // The account was refused, not the scan: it stays this visitor's until they sign in.
      if ((code === 401 || code === 403) && (await guestUsable(guest))) {
        setStep("sign");
        return;
      }
      if (![401, 403, 404].includes(code)) {
        setError(refused(reason));
        setStep("look");
        return;
      }
      // Already saved, from the other screen: it opens for whoever is signed in.
      forgetGuest();
    }
    if (location.pathname.startsWith("/scene")) location.reload();
    else location.replace(placeUrl(id));
  }, [guest, finish, id]);

  // Back from Google, signed in.
  const resumed = useRef(false);
  useEffect(() => {
    if (resumed.current || !guest?.save || !signedIn()) return;
    resumed.current = true;
    void Promise.resolve().then(save);
  }, [guest, save]);

  /** Before leaving for Google: everything stored, and an address to come back to. */
  const leave = useCallback(async () => {
    if (!guest) return;
    await finish?.();
    keepGuest({ ...guest, save: true });
    history.replaceState(null, "", placeUrl(id));
  }, [guest, finish, id]);

  const saveable = guest && (scanned || ((shown || !!scene.scanId) && !arriving));
  return (
    <div className="guest">
      {still && !shown && <img className="guest-still" src={still} alt="" />}
      <div
        className="stage"
        ref={host}
        data-shown={shown || undefined}
        onPointerDown={() => setHeld(true)}
        onWheel={() => setHeld(true)}
      />
      <div className="guest-top">
        <a className="guest-round" href={HOME} aria-label="Close" title="Close">
          <X />
        </a>
        {arriving && !scanned && (
          <span className="guest-live">
            <i className="live-dot" />
            Live
          </span>
        )}
        <span className="guest-gap" />
        {shown && (
          <button
            className="guest-round"
            aria-label={wallsAction}
            title={wallsAction}
            role="switch"
            aria-checked={walls}
            onClick={() => {
              room?.view.cutaway(walls);
              setWalls(!walls);
            }}
          >
            <Map />
          </button>
        )}
        {shown && held && (
          <button
            className="guest-round"
            aria-label="See it all"
            title="See it all"
            onClick={() => setHeld(false)}
          >
            <Focus />
          </button>
        )}
        <GuestMenu place={id} />
        <AccountFrame place={id} />
      </div>
      {!shown &&
        !showCode &&
        !sending &&
        (scene.stoppedAt && scene.scanId ? (
          <div className="scene-status" role="status" aria-label="Building your scan">
            Building your scan
          </div>
        ) : (
          <Busy label="Building your scan" />
        ))}
      {showCode && (
        <section className="guest-code" aria-label="Phone">
          <h1>Scan with your phone</h1>
          <PhoneCode id={id} />
        </section>
      )}
      <div className="guest-bottom">
        {sending && <Doing sending={sending} build={build} />}
        {error && <p role="alert">{error}</p>}
        {!guest ? (
          <>
            <button
              className="guest-main"
              disabled={!!sending && sending.fraction < 1}
              onClick={() => location.assign(placeUrl(id))}
            >
              <Check />
              Open scan
            </button>
            {scanned && sending?.fraction === 1 && (
              <a
                href={"/scan#" + encodeURIComponent(id)}
                className="guest-again"
                onClick={(event) => {
                  if (event.currentTarget.href === location.href) location.reload();
                }}
              >
                {build?.step === "failed" ? "Scan again" : "Scan more"}
              </a>
            )}
          </>
        ) : saveable ? (
          <>
            <button
              className="guest-main"
              disabled={step === "saving"}
              aria-busy={step === "saving"}
              onClick={() => (signedIn() ? void save() : setStep("sign"))}
            >
              {step === "saving" && <LoaderCircle className="spin" aria-hidden />}
              Save and get the detailed scan
            </button>
            {scanned && step !== "saving" && (
              <a className="guest-again" href="/scan">
                Scan more
              </a>
            )}
          </>
        ) : !showCode && !joined ? (
          <button className="guest-main" onClick={() => setCode(true)}>
            <Smartphone />
            Scan with phone
          </button>
        ) : null}
      </div>
      {step === "sign" && (
        <div className="guest-sign" role="dialog" aria-label="Save your scan">
          <button
            className="guest-round"
            aria-label="Back"
            title="Back"
            onClick={() => setStep("look")}
          >
            <X />
          </button>
          <div className="scene-browser">
            <SignIn
              title="Save your scan"
              before={leave}
              retry={() => {
                if (signedIn()) void save();
              }}
            />
          </div>
        </div>
      )}
    </div>
  );
}
