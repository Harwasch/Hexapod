import { useEffect, useRef, useState, type MouseEvent } from "react";
import { ArrowLeft, Focus, Layers, Plus } from "lucide-react";
import { join, type Sensor } from "./room";
import type { LayerName } from "./stage";
import type { Snapshot } from "./store";
import { Timeline } from "./timeline";
import { isBrowserSession, type Failure } from "./api";
import { devices } from "./devices";
import { trash, UNDO_KEY } from "./trash";
import { Confirm } from "./Confirm";
import { LiveDot } from "./LiveDot";
import { AddDevice } from "./AddDevice";
import { AgentCard } from "./AgentCard";
import { AfterStop } from "./AfterStop";
import { ScanStatus } from "./ScanStatus";
import { useScanProgress } from "./useScanProgress";
import { Slab } from "./Slab";
import { ScaleBar } from "./ScaleBar";
import { useSettings } from "@/state/settings";
import { NavigationChoice } from "./NavigationChoice";
import { PlaceMenu } from "./PlaceMenu";
import { SensorPanel } from "./SensorPanel";
import { defaults, show } from "./views";
import { ViewSwitch } from "./ViewSwitch";
import { useImprovement } from "./useImprovement";
import { same } from "./same";
import { Busy, Offline } from "./Status";
import { PlaceScenes } from "./placeScenes/PlaceScenes";
type Session = ReturnType<typeof join>;
/**
 * Back to the list in this document, as the browser's Back does: no reload, so the list shows
 * at once from memory. A modified click (new tab, new window) keeps the plain link.
 */
function toPlaces(event: MouseEvent<HTMLAnchorElement>) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
    return;
  event.preventDefault();
  history.pushState(null, "", "scene.html");
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}
/**
 * Run after the next paint, or within 100 ms where frames do not run (a hidden tab). Leaving a
 * place tears down WebGL, Spark and the room; a click on Back flushes effects before the
 * browser paints, so the list waited for that teardown (seconds on a busy GPU) to show.
 */
function afterPaint(run: () => void) {
  let done = false;
  const once = () => {
    if (done) return;
    done = true;
    run();
  };
  requestAnimationFrame(() => setTimeout(once));
  setTimeout(once, 100);
}
export default function RoomView({
  initial,
  onFailure,
}: {
  initial: Snapshot;
  onFailure: (failure: Failure) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [model, setModel] = useState({
    scene: initial.scene,
    name: initial.scene.name,
    sensors: [] as Sensor[],
    status: "Connecting",
  });
  const [on, setOn] = useState<LayerName[]>(defaults);
  const [cursor, setCursor] = useState<number | null>(null);
  // Open, like its miniature. Off while a scan records: a cut refits as the mesh grows, and
  // walls vanishing toward the camera read as lost mesh.
  const [cut, setCut] = useState(() => !initial.scene.scanId || !!initial.scene.stoppedAt);
  const [placing, setPlacing] = useState<string>();
  const [deleting, setDeleting] = useState(false);
  const [adding, setAdding] = useState(false);
  useEffect(() => {
    if (!host.current) return;
    const session = join(
      host.current,
      initial,
      (name, sensors, status, scene) => {
        if (status !== "Online") setCursor(null);
        // Keep the old model when a poll changed nothing: no re-render of the whole place.
        const next = { name, sensors, status, scene };
        setModel((current) => (same(current, next) ? current : next));
      },
      onFailure,
    );
    setSession(session);
    const finished = !initial.scene.scanId || !!initial.scene.stoppedAt;
    session.view.cutaway(finished);
    if (finished) session.view.compose();
    show(session, defaults);
    if (import.meta.env.DEV)
      Object.assign(window, {
        sceneBench: {
          stats: session.stats,
          samples: session.view.samples,
          look: (eye: number[], target: number[]) => session.view.look(eye, target),
          visible: (name: LayerName, on: boolean) => session.view.visible(name, on),
        },
      });

    return () => {
      if (import.meta.env.DEV) Reflect.deleteProperty(window, "sceneBench");
      afterPaint(() => session.dispose());
    };
  }, [initial, onFailure]);
  const navigation = useSettings((s) => s.navigation);
  useEffect(() => session?.view.navigation(navigation), [session, navigation]);
  const improvement = useImprovement(model.scene, session);
  const { progress, refresh } = useScanProgress(
    model.scene.id,
    model.scene.scanId,
    !!model.scene.stoppedAt,
  );

  const online = model.status === "Online";
  const history = cursor !== null;
  const past = history ? session?.state.store.getState().review?.sensors : null;
  const groups = devices(model.sensors);
  const count = past ? devices(past).length : groups.length;
  const arriving = model.sensors.some((s) => s.fresh);
  const simulator = on.includes("Agent model");
  const scoped = isBrowserSession();
  const empty = !model.sensors.length && !model.scene.version;
  const first = online && empty && !history && !scoped;
  const recording = !!model.scene.scanId && !model.scene.stoppedAt;
  return (
    <>
      <header className="bar">
        <a className="ic" aria-label="Places" href="scene.html" onClick={toPlaces}>
          <ArrowLeft />
        </a>
        <h1>{model.name}</h1>
        <LiveDot scene={model.scene} active={arriving} online={online} history={history} />
        {/* In Scan each device says so itself. */}
        {simulator && model.sensors.some((s) => s.simulated) && (
          <small className="mark">Simulated</small>
        )}
        <span className="gap-fill" />
        <PlaceMenu onDelete={() => setDeleting(true)}>
          {!history && improvement.control}
          <NavigationChoice />
        </PlaceMenu>
      </header>
      <main>
        <div className="stage" ref={host} />
        <ScanStatus
          online={online}
          history={history}
          recording={recording}
          arriving={arriving}
          empty={empty}
          progress={progress}
        />
        {model.status === "Offline" ? (
          <Offline onRetry={() => location.reload()} />
        ) : (
          !online && <Busy label="Connecting" />
        )}
        {first && (
          <div className="blank first-scan">
            <Slab />
            <button className="primary" onClick={() => setAdding(true)}>
              <Plus />
              Add device
            </button>
          </div>
        )}
        {simulator && (
          <div className="blank no-model">
            <Slab />
          </div>
        )}
        <button
          aria-label="Reset camera"
          title="Reset"
          className="ic reset"
          onClick={() => session?.view.reset()}
        >
          <Focus />
        </button>
        <button
          aria-label="Cutaway"
          title="Cutaway"
          aria-pressed={cut}
          className="ic cutaway"
          onClick={() => {
            session?.view.cutaway(!cut);
            setCut(!cut);
          }}
        >
          <Layers />
        </button>
        {deleting && (
          <Confirm
            title={"Delete " + model.name + "?"}
            onClose={() => setDeleting(false)}
            onConfirm={async () => {
              await trash.place(model.scene.id);
              sessionStorage.setItem(
                UNDO_KEY,
                JSON.stringify({ id: model.scene.id, name: model.name }),
              );
              location.assign("scene.html");
            }}
          />
        )}
        {session && <ScaleBar view={session.view} />}
        {session && !history && <PlaceScenes session={session} place={model.scene.id} />}
        {session && !history && !simulator && model.scene.scanId && (
          <AfterStop
            key={model.scene.scanId}
            scene={model.scene.id}
            scan={model.scene.scanId}
            progress={progress}
            centre={() => session.view.centre()}
            onStarted={refresh}
          />
        )}
      </main>
      <section className="panel" data-view={simulator ? "simulator" : "scan"}>
        <ViewSwitch session={session} on={on} setOn={setOn} />
        <aside data-count={count} data-first={first || undefined}>
          {simulator && !scoped && <AgentCard id={model.scene.id} />}
          {/* Still mounted in Simulator: a live camera's picture keeps reaching the model. */}
          <div className="devices" hidden={simulator}>
            {session &&
              groups.map(({ primary: s, members }) => (
                <SensorPanel
                  editing={placing === s.id}
                  edit={(on) => setPlacing(on ? s.id : undefined)}
                  members={members}
                  hidden={
                    !on.includes("Live") ||
                    (!!past && !past.some((row) => members.some((m) => m.id === row.id)))
                  }
                  key={s.id}
                  sensor={s}
                  session={session}
                  cursor={cursor}
                />
              ))}
            {!history && !scoped && (
              <AddDevice
                id={model.scene.id}
                paired={model.sensors.some((s) => s.bridge)}
                tile={!first}
                open={adding}
                setOpen={setAdding}
              />
            )}
          </div>
        </aside>
        {session && online && model.scene && (
          <Timeline
            key={model.scene.scanId}
            session={session}
            place={model.scene.id}
            live={recording && arriving}
            onCursor={setCursor}
          />
        )}
      </section>
    </>
  );
}
