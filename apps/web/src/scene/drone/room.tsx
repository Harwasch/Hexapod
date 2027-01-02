import type { ComponentProps, ReactNode } from "react";
import { read, sceneBase, SceneError } from "../api";
import { join as connect } from "../room";
import { Flight, left, type Frame, type Signal, type Log } from "./flight";
import { marker } from "./marker";
import { framing } from "./framing";
import { Mission } from "./Mission";
import RoomView from "../RoomView";
import "./drone.css";

export default function FlightRoom(props: ComponentProps<typeof RoomView>) {
  return <RoomView {...props} connect={join} />;
}

declare module "../room" {
  interface Sensor {
    drone?: {
      frame?: Frame;
      signal: Signal;
      label: string;
      scan?: string;
      primary: boolean;
      mission?: () => ReactNode;
    };
  }
}

const names = {
  grounded: "Grounded",
  takingOff: "Taking off",
  flying: "Flying",
  landing: "Landing",
  unknown: "Unknown",
};
const states = { stale: "Stale", lost: "Lost", waiting: "Waiting", ended: "Ended" };
type Session = ReturnType<typeof connect>;
function follow(session: Session, scene: string, id: string, changed: () => void) {
  const flight = new Flight(id);
  const attachment = session.view.attach((context, surfaces) => marker(context, surfaces, flight));
  const abort = new AbortController();
  const { signal } = abort;
  let next = 0;
  let pending = false;
  let drawn = "";
  let reached = -Infinity;
  const online = () => performance.now() - reached < 8000;
  function refresh() {
    const now = performance.now();
    const key = String(flight.latest?.version) + flight.signal(now) + String(online());
    if (key === drawn) return;
    drawn = key;
    attachment.layer.invalidate();
    changed();
  }
  async function poll() {
    const now = performance.now();
    if (signal.aborted || document.hidden || pending || now < next) return;
    pending = true;
    const after = flight.latest?.version ?? 0;
    try {
      const log = await read<Log>(
        sceneBase(scene) + "/drone/" + encodeURIComponent(id) + "?after=" + String(after),
        AbortSignal.any([signal, AbortSignal.timeout(4000)]),
      );
      if (signal.aborted) return;
      reached = performance.now();
      const added = flight.accept(
        log,
        now,
        performance.now(),
        session.state.store.getState().elements,
      );
      // Only consecutive revisions can advance the room. The normal snapshot
      // poll resolves gaps, corrections, other publishers, and removals.
      for (const element of added)
        session.state.apply({
          op: "upsert",
          version: element.version,
          element,
          ms: Date.parse(element.createdAt),
        });
      refresh();
      if (flight.stopped) clearInterval(timer);
    } catch (error) {
      if (error instanceof SceneError && [401, 403, 404].includes(error.status)) {
        clearInterval(timer);
        flight.frames = [];
        attachment.layer.group.visible = false;
        reached = -Infinity;
        attachment.remove();
        abort.abort();
        changed();
      }
    } finally {
      pending = false;
      next = now + (flight.signal(performance.now()) === "lost" ? 2000 : 500);
    }
  }
  const timer = setInterval(() => {
    refresh();
    void poll();
  }, 250);
  void poll();
  return {
    flight,
    position: attachment.layer.position,
    online,
    dispose() {
      clearInterval(timer);
      if (!signal.aborted) attachment.remove();
      abort.abort();
    },
  };
}

/** LiveKit carries the other cameras. A drone reports through HTTPS only. */
function join(...[host, initial, update, failed]: Parameters<typeof connect>): Session {
  const following = new Map<string, ReturnType<typeof follow>>();
  let fit: ReturnType<typeof framing> | undefined;
  let last: Parameters<typeof update> | undefined;
  let closed = false;
  let leading = "";
  function draw() {
    if (closed || !last) return;
    const [name, sensors, status, scene] = last;
    const primary = [...following.values()]
      .map(({ flight }) => flight)
      .filter((f) => !f.stopped)
      .sort((a, b) => (b.latest?.version ?? 0) - (a.latest?.version ?? 0))[0];
    leading = primary?.id ?? "";
    if (primary && !fit) {
      fit = framing(host, session, () => {
        const live = following.get(leading);
        return live?.flight.latest ? live.position : undefined;
      });
    }
    if (!primary && fit) {
      fit.dispose();
      fit = undefined;
    }
    const framingView = fit;
    const rows = sensors.map((s) => {
      const live = following.get(s.id);
      if (!live) return s;
      const { flight } = live;
      const signal = flight.signal(performance.now());
      const latest = flight.latest;
      const fresh = signal === "live";
      const state = latest?.drone;
      const scan = session.state.store.getState().scans.find((row) => row.sensorId === s.id);
      const label = !fresh
        ? states[signal]
        : !state
          ? "Waiting"
          : state.tracking === "locked"
            ? names[state.flight]
            : state.tracking === "weak"
              ? "Weak"
              : "Searching";
      return {
        ...s,
        fresh: fresh && !flight.landed,
        replayable: false,
        lastSeen: latest?.drone.capturedMs,
        drone: {
          frame: flight.landed ? undefined : latest,
          signal,
          label: flight.landed ? "Landed" : label,
          scan: !scan?.stoppedAt && !flight.stopped ? scan?.id : undefined,
          primary: flight === primary,
          mission:
            framingView && flight === primary && latest
              ? () => (
                  <Mission
                    key={s.id}
                    host={host}
                    scene={initial.scene.id}
                    session={session}
                    fit={framingView}
                    position={live.position}
                    flight={flight}
                    simulated={s.simulated}
                    time={fresh ? left(latest) : undefined}
                  />
                )
              : undefined,
        },
      };
    });
    const http =
      rows.every((s) => s.kind === "drone") && [...following.values()].some((f) => f.online());
    update(name, rows, http ? "Online" : status, scene);
  }
  function roster() {
    if (closed || !last) return;
    const drones = last[1].filter((s) => s.kind === "drone");
    for (const [id, live] of following)
      if (!drones.some((s) => s.id === id)) {
        live.dispose();
        following.delete(id);
      }
    for (const s of drones)
      if (!following.has(s.id)) following.set(s.id, follow(session, initial.scene.id, s.id, draw));
    draw();
  }
  const session = connect(
    host,
    initial,
    (...args) => {
      last = args;
      if (!following.size && !args[1].some((s) => s.kind === "drone")) update(...args);
      else queueMicrotask(roster); // connect can publish the initial roster synchronously.
    },
    failed,
  );
  return {
    ...session,
    dispose() {
      closed = true;
      fit?.dispose();
      for (const live of following.values()) live.dispose();
      session.dispose();
    },
  };
}
