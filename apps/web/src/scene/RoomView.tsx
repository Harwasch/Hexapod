import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type MouseEvent,
} from "react";
import { ArrowLeft, Focus, ScanLine, Scissors } from "lucide-react";
import { join, type Sensor } from "./room";
import type { LayerName } from "./stage";
import type { Snapshot } from "./store";
import { Timeline } from "./timeline/Timeline";
import { tints } from "./timeline/lanes";
import { isBrowserSession, type Failure } from "./api";
import { devices } from "./devices";
import { trash, UNDO_KEY } from "./trash";
import { Confirm, Undo } from "./Confirm";
import { LiveDot } from "./LiveDot";
import { AddDevice, FirstDevice } from "./AddDevice";
import { AgentCard } from "./AgentCard";
import { AfterStop } from "./AfterStop";
import { ScanStatus } from "./ScanStatus";
import { useScanProgress } from "./useScanProgress";
import { ScaleBar } from "./ScaleBar";
import { useSettings } from "@/state/settings";
import { NavigationChoice } from "./NavigationChoice";
// Accounts mount. Leave legacy place controls alone with the switch off.
import { usePlaceAccess } from "../account/places";
import { PlaceMenu } from "./PlaceMenu";
import { useRoomFraming } from "./useRoomFraming";
import { useDeviceSheet } from "./useDeviceSheet";
import { DeviceSheet, DeviceButton } from "./DeviceSheet";
import { SensorPanel } from "./SensorPanel";
import { defaults, show } from "./views";
import { ViewSwitch } from "./ViewSwitch";
import { useImprovement } from "./useImprovement";
import { same } from "./same";
import { Busy, Offline } from "./Status";
import { PlaceScenes } from "./placeScenes/PlaceScenes";
import { DrawView } from "./draw/DrawView";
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
  // Off by default: a cut refits as the mesh grows during a scan, and walls
  // vanishing toward the camera read as lost mesh. One tap turns it on.
  const [cut, setCut] = useState(false);
  const [placing, setPlacing] = useState<string>();
  const [deleting, setDeleting] = useState(false);
  // Here and not in the timeline: deleting the newest scan starts a new timeline.
  const [undo, setUndo] = useState<string>();
  const clearUndo = useCallback(() => setUndo(undefined), []);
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
    const inputs = ["pointerdown", "wheel", "keydown", "click"];
    for (const event of inputs) window.addEventListener(event, session.state.touched, true);
    session.view.cutaway(false);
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
      for (const event of inputs) window.removeEventListener(event, session.state.touched, true);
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

  const { edit } = usePlaceAccess(model.scene.id);
  const online = model.status === "Online";
  const history = cursor !== null;
  const past = history ? session?.state.store.getState().review?.sensors : null;
  const groups = devices(model.sensors);
  const colours = tints(groups);
  const count = past ? devices(past).length : groups.length;
  const arriving = model.sensors.some((s) => s.fresh);
  const recording = !!model.scene.scanId && !model.scene.stoppedAt;
  const empty = !model.sensors.length && !model.scene.version;
  // Known only once connected: until then a place full of sensors also counts none.
  const first = online && !history && empty && !isBrowserSession();
  const simulator = on.includes("Agent model");
  const sheet = useDeviceSheet(first, simulator);
  const reset = useRoomFraming(host, session, sheet.mobile);
  const picture =
    !history && !simulator && groups.find(({ primary }) => primary.fresh && primary.track)?.primary;
  const live = history ? undefined : groups.filter(({ primary }) => primary.fresh).length;
  const starting = first && sheet.mobile;
  const switcher = <ViewSwitch session={session} on={on} setOn={setOn} />;
  return (
    <>
      <header className="room-head">
        <a aria-label="Places" href="scene.html" onClick={toPlaces}>
          <ArrowLeft />
        </a>
        <span className="logo">
          <ScanLine />
        </span>
        <h1>{model.name}</h1>
        <LiveDot scene={model.scene} active={arriving} online={online} history={history} />
        <PlaceMenu onDelete={edit ? () => setDeleting(true) : undefined}>
          {!history && improvement.control}
          <NavigationChoice />
        </PlaceMenu>
        {!sheet.mobile && switcher}
      </header>
      <main className="room-stage">
        <div className="stage" ref={host} />
        {session && !history && on.includes("Photo") && (
          <RoomDraw session={session} place={model.scene.id} online={online} />
        )}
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
        <button aria-label="Reset camera" className="reset" onClick={reset}>
          <Focus />
          Reset
        </button>
        <button
          aria-label="Cutaway"
          title="Cutaway"
          aria-pressed={cut}
          className="cutaway"
          onClick={() => {
            session?.view.cutaway(!cut);
            setCut(!cut);
          }}
        >
          <Scissors />
          Cutaway
        </button>
        {edit && deleting && (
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
        {session && <PlaceScenes session={session} place={model.scene.id} at={cursor} />}
        {session && !history && model.scene.scanId && (
          <AfterStop
            key={model.scene.scanId}
            scene={model.scene.id}
            scan={model.scene.scanId}
            progress={progress}
            centre={() => session.view.centre()}
            onStarted={refresh}
          />
        )}
        {sheet.mobile && !starting && (
          <div className="room-controls">
            {switcher}
            <DeviceButton sheet={sheet} count={count} live={live} simulator={simulator} />
          </div>
        )}
      </main>
      <DeviceSheet sheet={sheet} count={count} first={starting}>
        {simulator && !isBrowserSession() && <AgentCard id={model.scene.id} />}
        {!history && !isBrowserSession() && (
          <AddDevice
            id={model.scene.id}
            paired={model.sensors.some((s) => s.bridge)}
            arriving={arriving}
            coded={first}
          />
        )}
        <h2>
          {sheet.mobile ? "Devices" : "Sensors"} <b>{count}</b>
          {sheet.mobile && count > 1 && live !== undefined && (
            <span className="live-count">{live} live</span>
          )}
        </h2>
        {first && <FirstDevice id={model.scene.id} />}
        {session &&
          groups.map(({ primary: s, members }) => (
            <SensorPanel
              picture={sheet.mobile && picture === s ? sheet.show : undefined}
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
              tint={colours.get(s.id) ?? "#5898ff"}
            />
          ))}
      </DeviceSheet>
      {session && online && !starting && model.scene && (
        <Timeline
          key={model.scene.scanId}
          session={session}
          place={model.scene.id}
          sensors={model.sensors}
          live={recording && arriving}
          onCursor={setCursor}
          onDeleted={setUndo}
        />
      )}
      {session && undo && <Undo onDone={clearUndo} onUndo={() => session.restoreScan(undo)} />}
    </>
  );
}

// A group switch releases the old camera and tears down Auto, including
// cancellation of any preparation still in progress.
function RoomDraw({
  session,
  place,
  online,
}: {
  session: Session;
  place: string;
  online: boolean;
}) {
  const { state } = session;
  const shown = useSyncExternalStore(state.store.subscribe, () => state.scenes(Infinity));
  return (
    <DrawView
      key={place}
      place={place}
      aligned={shown.aligned}
      group={shown.current ?? undefined}
      view={session.view.draw}
      wake={session.wakeDraw}
      presence={online ? session.drawPresence : undefined}
      poll={session.drawPoll}
    />
  );
}
