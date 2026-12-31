import type { ComponentProps } from "react";
import { SceneError } from "../api";
import { same } from "../same";
import type { Zone } from "./areas";
import { Decision, type Choice } from "./decision";
import type { Flight } from "./flight";
import type { Question, Receipt } from "./Question";
import { readMission, sendAnswer, type Offer } from "./missionApi";

export interface Board {
  scan: string;
  leg?: number;
  zones: Zone[];
  question?: Omit<ComponentProps<typeof Question>, "simulated"> & { id: string; version: number };
  receipt?: ComponentProps<typeof Receipt>;
  status?: string;
}

export function watch(
  scene: string,
  scan: string,
  flight: Flight,
  render: (board?: Board) => void,
) {
  const controller = new AbortController();
  const { signal } = controller;
  const timeout = () => AbortSignal.any([signal, AbortSignal.timeout(3500)]);
  let zones: Zone[] = [];
  let leg: number | undefined;
  let offer: Offer | undefined;
  let decision: Decision | undefined;
  let last = -Infinity;
  let sequence = -1;
  let reached = -Infinity;
  let closedUntil = -Infinity;
  let next = 0;
  let busy = false;
  let offline = false;
  let disputed = false;
  let sending: Decision | undefined;
  let drawn: Zone[] | undefined;
  let prior = "";
  const online = () => !offline && !document.hidden && navigator.onLine;

  function paint() {
    if (signal.aborted || !zones.length) return;
    const now = performance.now();
    const d = decision;
    const shown = offer;
    const view = d?.view(now, flight, online());
    const board: Board = { scan, leg, zones };
    if (view && !view.hidden && d) {
      if (view.receipt) {
        board.receipt = { ...view.receipt };
        if (!view.receipt.phoneDecided) {
          if (!online()) board.receipt.status = "Offline";
          else if (now - reached >= 3000) board.receipt.status = "Stale";
        }
      } else if (shown)
        board.question = {
          id: d.id,
          area: shown.area,
          cost: shown.cost,
          version: shown.version,
          seconds: view.seconds,
          status: disputed || shown.leg !== flight.latest?.drone.leg ? "Stale" : view.status,
          answer: (choice) => {
            void choose(d, shown, choice);
          },
        };
    } else if (!online()) board.status = "Offline";
    else if (now - reached >= 3000) board.status = "Stale";
    else if (now < closedUntil) board.status = "Closed";
    const key = JSON.stringify([
      leg,
      d?.id,
      board.question?.status,
      board.question?.seconds,
      board.receipt,
      board.status,
    ]);
    if (drawn === zones && prior === key) return;
    prior = key;
    drawn = zones;
    render(board);
  }
  function failure(error: unknown) {
    if (signal.aborted) return;
    if (error instanceof SceneError && [401, 403, 404].includes(error.status)) {
      render();
      stop();
      return;
    }
    if (error instanceof SceneError && error.status === 409) {
      decision?.failed();
    } else offline = true;
    paint();
  }
  async function choose(d: Decision, shown: Offer, choice: Choice) {
    if (
      signal.aborted ||
      d !== decision ||
      shown !== offer ||
      disputed ||
      shown.leg !== flight.latest?.drone.leg ||
      !d.take(performance.now(), flight, online())
    )
      return;
    sending = d;
    paint();
    try {
      const result = await sendAnswer(scene, scan, shown, choice, timeout());
      if (signal.aborted || d !== decision) return;
      d.settle(result.choice, result.phoneDecided, performance.now());
      paint();
    } catch (error) {
      if (d !== decision) return;
      d.failed();
      failure(error);
    } finally {
      if (sending === d) sending = undefined;
    }
    next = 0;
  }

  async function poll(start: number) {
    busy = true;
    try {
      const state = await readMission(scene, scan, timeout());
      if (signal.aborted || state.now <= last) return;
      if (state.sequence !== undefined && state.sequence < sequence) return;
      last = state.now;
      if (state.leg !== undefined && flight.latest?.drone.leg !== state.leg) {
        decision = undefined;
        zones = [];
        render();
        return;
      }
      leg = state.leg;
      if (state.sequence !== undefined) sequence = state.sequence;
      const q = state.offer;
      const phone = state.phoneDecided === true;
      if (!q && state.answer) {
        // The final POST may arrive several maps after withdrawal.
        const a = state.answer;
        if (!decision) decision = new Decision(a.questionId, JSON.stringify(a.shown));
        if (a.questionId !== decision.id || (offer && !same(a.shown, offer.shown)))
          throw Error("Different proposal");
        if (phone || sending !== decision) decision.settle(a.choice, phone, performance.now());
      } else if (q?.id !== decision?.id || q?.leg !== offer?.leg) {
        // A withdrawal can also mean a changed map or a landing. Without
        // a receipt we cannot say whether someone chose to scan.
        closedUntil =
          !q && offer && offer.leg === state.leg && state.now < offer.expires
            ? performance.now() + 2200
            : -Infinity;
        decision = q ? new Decision(q.id, q.identity) : undefined;
        offer = q;
        disputed = false;
      }
      if (decision && q) {
        if (disputed || q.identity !== decision.identity) {
          disputed = true;
          paint();
          return;
        }
        decision.observe(start, state.now, q.expires);
        if (q.choice && (phone || sending !== decision))
          decision.settle(q.choice, phone, performance.now());
      }
      if (!same(zones, state.zones)) zones = state.zones;
      reached = start;
      offline = false;
      if (!zones.length) render();
      paint();
    } catch (error) {
      failure(error);
    } finally {
      busy = false;
      next = start + (offline ? 2000 : 1000);
    }
  }
  function tick() {
    const now = performance.now();
    if (!busy && !document.hidden && navigator.onLine && now >= next) void poll(now);
    paint();
  }
  function interrupt() {
    offline = true;
    next = 0;
    tick();
  }
  const timer = setInterval(tick, 250);
  document.addEventListener("visibilitychange", interrupt);
  window.addEventListener("offline", interrupt);
  window.addEventListener("online", interrupt);
  tick();
  function stop() {
    controller.abort();
    clearInterval(timer);
    document.removeEventListener("visibilitychange", interrupt);
    window.removeEventListener("offline", interrupt);
    window.removeEventListener("online", interrupt);
  }
  return stop;
}
