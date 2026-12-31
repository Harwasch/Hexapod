import { useCallback, useMemo, useEffect, useRef, useState, type MouseEvent } from "react";
import { Vector3 } from "three";
import {
  ArrowLeft,
  Box,
  Focus,
  Video,
  Map,
  Pencil,
  Layers,
  ChevronRight,
  Grid2X2,
} from "lucide-react";
import { join, type Sensor } from "./room";
import type { LayerName } from "./stage";
import type { Snapshot } from "./store";
import { Timeline } from "./timeline/Timeline";
import { stamp } from "./timeline/times";
import { tints } from "./timeline/recordings";
import { isBrowserSession, type Failure } from "./api";
import { devices } from "./devices";
import { trash, UNDO_KEY } from "./trash";
import { Confirm, Undo } from "./Confirm";
import { LiveDot } from "./LiveDot";
import { AddDevice, FirstDevice } from "./AddDevice";
import { AgentCard } from "./AgentCard";
import { AfterStop } from "./AfterStop";
import { current, finished, fractionOf, phaseOf } from "./progress";
import { useScanTrace } from "./ScanTrace";
import { ScanStatus } from "./ScanStatus";
import { useScanProgress } from "./useScanProgress";
import { ScaleBar } from "./ScaleBar";
import { useSettings } from "@/state/settings";
import { Expert, type Section } from "./expert/Expert";
import { useRoomTools } from "./useRoomTools";
import { RoomMenu } from "./RoomMenu";
import { committed } from "./layers/agent";
import { useRoomFraming } from "./useRoomFraming";
import { DeviceSheet } from "./DeviceSheet";
import { SensorPanel } from "./SensorPanel";
import { defaults, show, layersFor } from "./views";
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
function toPlaces(event: MouseEvent<HTMLAnchorElement>, place: string) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
    return;
  event.preventDefault();
  history.pushState({ place }, "", "scene.html");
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
  connect = join,
  onFailure,
}: {
  initial: Snapshot;
  connect?: typeof join;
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
  const [cut, setCut] = useState(true);
  const [placing, setPlacing] = useState<string>();
  const [deleting, setDeleting] = useState(false);
  // Here and not in the timeline: deleting the newest scan starts a new timeline.
  const [undo, setUndo] = useState<string>();
  const clearUndo = useCallback(() => setUndo(undefined), []);
  useEffect(() => {
    if (!host.current) return;
    const session = connect(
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
    session.view.cutaway(true);
    session.view.grid(false);
    show(session, defaults);
    if (import.meta.env.DEV)
      Object.assign(window, {
        sceneBench: {
          stats: session.stats,
          project: (point: number[]) =>
            session.view.project(new Vector3().fromArray(point)).toArray(),
          samples: session.view.samples,
          look: (eye: number[], target: number[]) => session.view.look(eye, target),
          visible: (name: LayerName, on: boolean) => session.view.visible(name, on),
        },
      });

    return () => {
      if (import.meta.env.DEV) Reflect.deleteProperty(window, "sceneBench");
      afterPaint(() => session.dispose());
    };
  }, [initial, onFailure, connect]);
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
  const groups = useMemo(() => devices(model.sensors), [model.sensors]);
  const colours = tints(groups);
  const [replays, setReplays] = useState<Set<string>>(() => new Set());
  const reportReplay = useCallback((id: string, present: boolean) => {
    setReplays((before) => {
      const next = new Set(before);
      if (present) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const count = history
    ? groups.filter(
        ({ primary, members }) =>
          replays.has(primary.id) &&
          (!past || members.some((m) => past.some((p) => p.id === m.id))),
      ).length
    : groups.length;
  const arriving = model.sensors.some((s) => s.fresh);
  const recording = !!model.scene.scanId && !model.scene.stoppedAt;
  const empty = !model.sensors.length && !model.scene.version && !model.scene.stoppedAt;
  // Known only once connected: until then a place full of sensors also counts none.
  const first = online && !history && empty && !isBrowserSession();
  const simulator = on.includes("Agent model");
  const resetLayers = useCallback(() => {
    // Simulate has no layer switches. Its Photo fallback follows model availability below.
    if (simulator) return;
    if (session) show(session, defaults);
    setOn(defaults);
  }, [session, simulator]);
  const tools = useRoomTools(session, simulator, resetLayers);
  const { sheet } = tools;
  const { mobile, panel, close, show: open, picking } = sheet;
  const { reset, moved } = useRoomFraming(host, session, mobile);
  const owner = !isBrowserSession();
  const camera = panel && typeof panel === "object" ? panel.camera : undefined;
  const [missingAgent, setMissingAgent] = useState(false);
  const [hasModel, setHasModel] = useState(() => initial.elements.some(committed));
  useEffect(() => {
    if (!session || !simulator) return;
    const store = session.state.store;
    let available: boolean | undefined;
    const update = () => {
      const state = store.getState();
      const ready = (state.review ?? state).elements.some(committed);
      if (ready === available) return;
      available = ready;
      setHasModel(ready);
      session.view.visible("Photo", !ready);
    };
    update();
    return store.subscribe((next, prev) => {
      if (next.elements !== prev.elements || next.review !== prev.review) update();
    });
  }, [session, simulator]);
  useEffect(() => {
    if (
      (missingAgent && (panel === "model" || panel === "robot")) ||
      (panel === "timeline" && !online) ||
      (camera && !groups.some((group) => group.primary.id === camera))
    )
      close();
  }, [camera, close, groups, online, panel, missingAgent]);
  if (!camera && placing) setPlacing(undefined);
  function toggle() {
    const next = layersFor(simulator ? "Photo" : "Agent model");
    if (session) show(session, next);
    setOn(next);
    if (panel !== "expert") close();
  }
  function back(event: MouseEvent<HTMLAnchorElement>) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!panel && !simulator) return toPlaces(event, model.scene.id);
    event.preventDefault();
    if (panel) sheet.dismiss();
    else toggle();
  }
  useEffect(() => {
    session?.view.poseGuides(tools.expert || !!placing);
  }, [session, tools.expert, placing]);
  const drone = model.sensors.find((s) => s.drone?.primary);
  const add = {
    id: model.scene.id,
    paired: model.sensors.some((s) => s.bridge),
    arriving,
    drones: initial.droneScans === true && owner ? model.sensors.filter((s) => s.drone) : undefined,
  };
  const job = progress && current(progress);
  const busy = !!job && !finished(job);
  useScanTrace(
    session,
    model.scene.scanId,
    online && !history && !simulator && busy ? phaseOf(job) : null,
    job ? fractionOf(job) : null,
  );
  const status = (
    <ScanStatus
      online={online}
      history={history}
      recording={recording}
      arriving={arriving}
      drone={!!drone}
      empty={empty}
      progress={progress}
    />
  );
  const canScan = !first && !simulator && !history && owner;
  const more = canScan && online && busy;
  const scan = canScan && (
    <AddDevice {...add} more={more} again={online && job?.step === "failed"} onOpen={close} />
  );
  const [section, select] = useState<Section>("View");
  const [outlet, setOutlet] = useState<HTMLDivElement | null>(null);
  const expert = panel === "expert";
  const walls = (
    <button
      className="cutaway"
      aria-label="Walls"
      role="switch"
      aria-checked={!cut}
      onClick={() => {
        session?.view.cutaway(!cut);
        setCut(!cut);
      }}
    >
      <Map />
      Walls
      <span />
    </button>
  );
  const improve = (inline: boolean) =>
    session &&
    !history && (
      <AfterStop
        inline={inline}
        key={model.scene.scanId}
        keep={improvement.control}
        scene={model.scene.id}
        scan={model.scene.scanId}
        progress={progress}
        centre={() => session.view.centre()}
        onStarted={() => {
          close();
          refresh();
        }}
      />
    );
  function layer(name: LayerName) {
    const enabled = on.includes(name);
    session?.view.visible(name, !enabled);
    setOn(enabled ? on.filter((n) => n !== name) : [...on, name]);
  }
  const controls = !(first && mobile) && (
    <ViewSwitch
      sheet={sheet}
      simulator={simulator}
      toggle={toggle}
      live={online && arriving && !history}
      date={model.scene.stoppedAt}
      count={count}
      fresh={history ? undefined : groups.filter(({ primary }) => primary.fresh).length}
    >
      {mobile && scan}
    </ViewSwitch>
  );
  return (
    <div
      className="room"
      data-tools={expert ? (mobile ? "sheet" : "dock") : undefined}
      data-panel={typeof panel === "string" ? panel : camera ? "camera" : undefined}
      data-sim={simulator}
      data-first={first}
      data-past={history}
    >
      <header className="room-head">
        <a
          className="round"
          aria-label={panel || simulator ? "Back" : "Places"}
          href="scene.html"
          onClick={back}
        >
          <ArrowLeft />
        </a>
        <h1>{model.name}</h1>
        {!simulator && (
          <LiveDot scene={model.scene} active={arriving} online={online} history={history} />
        )}
        {more && !mobile && status}
        <div className="head-space" />
        {simulator ? <span className="sim-label">Simulated</span> : !mobile && scan}
        <RoomMenu
          place={model.scene.id}
          tools={tools}
          name={model.name}
          open={panel === "menu"}
          show={() => open("menu")}
          close={close}
          improve={improve(false)}
          onDelete={() => setDeleting(true)}
        >
          {first && <AddDevice {...add} coded />}
          {walls}
          {moved && (
            <button
              className="reset"
              aria-label="Reset camera"
              onClick={() => {
                close();
                reset();
              }}
            >
              <Focus />
              Centre
            </button>
          )}
          {simulator && owner && (
            <button className="model-open" onClick={() => open("model")}>
              <Box />
              Model and robot
            </button>
          )}
          {simulator && (count > 0 || owner) && (
            <button onClick={() => open("cameras")}>
              <Video />
              Cameras
            </button>
          )}
          {simulator && online && <button onClick={() => open("timeline")}>Timeline</button>}
          <button className="draw-open" onClick={() => open("draw")}>
            <Pencil />
            Draw
          </button>
          <button className="scenes-open" onClick={() => open("scenes")}>
            <Layers />
            Scenes
          </button>
        </RoomMenu>
      </header>
      <main className="room-stage">
        <div
          className="stage"
          ref={host}
          onPointerDown={() => {
            if (panel === "timeline" || panel === "cameras" || (camera && !placing)) close();
          }}
        />
        {session && !history && !simulator && (
          <DrawView
            key={model.scene.id}
            place={model.scene.id}
            view={session.view.draw}
            wake={session.wakeDraw}
            presence={online ? session.drawPresence : undefined}
            poll={session.drawPoll}
            active={panel === "draw"}
            resume={() => open("draw")}
          />
        )}
        {!history &&
          !simulator &&
          on.includes("Live") &&
          !camera &&
          panel !== "draw" &&
          drone?.drone?.mission?.()}
        {(!more || mobile) && status}
        {model.status === "Offline" ? (
          <Offline onRetry={() => location.reload()} />
        ) : (
          !online && <Busy label="Connecting" />
        )}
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

        {session && tools.scale && <ScaleBar view={session.view} />}
        {session && (
          <PlaceScenes
            session={session}
            place={model.scene.id}
            at={cursor}
            active={panel === "scenes"}
          />
        )}
        {first && <FirstDevice id={model.scene.id} />}
        {moved && !panel && (
          <button className="centre" aria-label="Reset camera" onClick={reset}>
            <Focus />
            Centre
          </button>
        )}
        {simulator && picking && (
          <button className="picking" onClick={() => open("model")}>
            {{ from: "Start", object: "Object", to: "Goal" }[picking]}
          </button>
        )}
        {simulator && !hasModel && owner && !panel && (
          <button className="model-start primary" onClick={() => open("model")}>
            <Box />
            Build model
          </button>
        )}
      </main>
      <DeviceSheet sheet={sheet} count={count} first={first} simulator={simulator}>
        {simulator && owner && (
          <div className="model-tools" hidden={panel !== "model" && panel !== "robot"}>
            <AgentCard id={model.scene.id} onMissing={setMissingAgent} />
          </div>
        )}
        <div className="camera-list" hidden={panel === "model" || panel === "robot"}>
          {session &&
            groups.map(({ primary: s, members }) => (
              <SensorPanel
                key={s.id}
                session={session}
                sensor={s}
                members={members}
                cursor={cursor}
                reportReplay={reportReplay}
                spots={!simulator && !panel}
                dismiss={close}
                enlarge={() => open({ camera: s.id })}
                expanded={camera === s.id}
                editing={placing === s.id}
                edit={(on) => setPlacing(on ? s.id : undefined)}
                hidden={
                  !on.includes("Live") ||
                  (!!camera && camera !== s.id) ||
                  (!!past && !past.some((row) => members.some((m) => m.id === row.id)))
                }
                tint={colours.get(s.id) ?? "--camera-1"}
              />
            ))}
          {!history && owner && !camera && <AddDevice {...add} camera coded={first} />}
        </div>
      </DeviceSheet>
      {expert && session && (
        <Expert
          view={session.view}
          cursor={cursor}
          sheet={sheet}
          cameras={
            !history || count > 0 ? (
              <>
                {groups
                  .filter(({ primary }) => !history || replays.has(primary.id))
                  .map(({ primary }) => (
                    <button
                      className="tool-camera"
                      key={primary.id}
                      aria-label={primary.name}
                      onClick={() => open({ camera: primary.id })}
                    >
                      <Video />
                      <span>{primary.name}</span>
                      <em>
                        {primary.simulated && "Simulated · "}
                        {history
                          ? "Replay"
                          : primary.fresh
                            ? "Live"
                            : primary.lastSeen
                              ? stamp(primary.lastSeen)
                              : "Offline"}
                      </em>
                      <ChevronRight />
                    </button>
                  ))}
                {mobile && (
                  <button
                    className="all-cameras"
                    aria-label="Cameras"
                    onClick={() => open("cameras")}
                  >
                    <Grid2X2 />
                    All cameras
                  </button>
                )}
                {(mobile || simulator || first) && !history && owner && (
                  <AddDevice {...add} camera coded={first} />
                )}
              </>
            ) : null
          }
          tools={tools}
          online={online && !(first && mobile)}
          agent={owner && !missingAgent}
          simulator={simulator}
          history={history}
          on={on}
          layer={layer}
          walls={walls}
          toggle={toggle}
          improve={improve(true)}
          outlet={setOutlet}
          section={section}
          select={select}
        />
      )}
      {!(mobile && expert) && controls}
      {session && online && !(first && mobile) && model.scene && (
        <Timeline
          key={model.scene.scanId}
          session={session}
          place={model.scene.id}
          sensors={model.sensors}
          live={recording && arriving}
          open={panel === "timeline"}
          setOpen={(value) => open(value ? "timeline" : null)}
          outlet={outlet && expert ? { node: outlet, section, simulator } : null}
          suspended={(mobile && expert) || (simulator && panel !== "timeline")}
          onCursor={setCursor}
          onDeleted={setUndo}
        />
      )}
      {session && undo && <Undo onDone={clearUndo} onUndo={() => session.restoreScan(undo)} />}
    </div>
  );
}
