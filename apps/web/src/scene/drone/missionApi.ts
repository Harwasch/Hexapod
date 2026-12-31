import type { components } from "@twin/contracts";
import { read, sceneBase, sceneHeaders, SceneError } from "../api";
import { same } from "../same";
import { validOutline, type Zone } from "./areas";
import { labels, type Choice } from "./decision";

type Outline = components["schemas"]["MissionOutline"];
type Snapshot = components["schemas"]["DroneBoard"];
type Receipt = components["schemas"]["DroneReceipt"];

export interface Offer {
  id: string;
  leg: number;
  identity: string;
  area: Zone;
  shown: Outline;
  cost: number;
  expires: number;
  version: number;
  choice?: Choice;
}

const url = (scene: string, scan: string) =>
  sceneBase(scene) + "/mission/" + encodeURIComponent(scan);

export function decode(board: Snapshot) {
  const now = Date.parse(board.now);
  if (!Number.isFinite(now)) throw Error("Missing server time");
  const map = board.areas;
  const zones: Zone[] = [];
  if (!map) return { now, zones };
  const { leg, question, sequence } = map;
  if (
    !Number.isSafeInteger(sequence) ||
    sequence < 0 ||
    !Number.isInteger(leg) ||
    leg < 0 ||
    leg > 255 ||
    !Array.isArray(map.done)
  )
    throw Error("Invalid map");
  const done = new Set(map.done);
  function add(group: Outline[], kind: Zone["kind"]) {
    if (!Array.isArray(group) || group.length > 64) throw Error("Invalid areas");
    const ids = new Set<string>();
    for (const outline of group) {
      if (!validOutline(outline) || ids.has(outline.id)) throw Error("Invalid outline");
      ids.add(outline.id);
      zones.push({ ...outline, kind: kind === "scan" && done.has(outline.id) ? "done" : kind });
    }
  }
  add(map.mayFly, "mayFly");
  add(map.scan, "scan");
  add(map.found, "found");
  add(map.avoid, "avoid");
  const answer = board.answer;
  const phoneDecided = board.phoneDecided === true;
  if (
    (phoneDecided && !answer) ||
    (answer &&
      (!answer.questionId ||
        answer.leg !== leg ||
        !Object.hasOwn(labels, answer.choice) ||
        !validOutline(answer.shown) ||
        answer.shown.source !== "found" ||
        answer.shown.floor == null ||
        answer.shown.ceiling == null))
  )
    throw Error("Invalid receipt");
  let offer: Offer | undefined;
  if (question) {
    const shown = map.found.find((a) => a.id === question.target);
    const cost = question.batteryPercent;
    const version = board.pictureVersion;
    const expires = Date.parse(question.expiresAt);
    if (
      shown?.source !== "found" ||
      shown.floor == null ||
      shown.ceiling == null ||
      zones.filter((a) => a.id === question.target).length !== 1 ||
      !question.id ||
      !Number.isFinite(expires) ||
      expires - now > 30000 ||
      !version ||
      !Number.isSafeInteger(version) ||
      version < 1 ||
      !Number.isFinite(cost) ||
      cost < 0 ||
      cost > 100 ||
      (answer && (answer.questionId !== question.id || !same(answer.shown, shown)))
    )
      throw Error("Unbound question");
    const area: Zone = { ...shown, kind: "found" };
    offer = {
      id: question.id,
      leg,
      identity: JSON.stringify([shown, question, leg, version]),
      area,
      shown,
      cost,
      expires,
      version,
      choice: answer?.choice,
    };
  }
  return { now, zones, leg, sequence, offer, answer, phoneDecided };
}

export async function readMission(scene: string, scan: string, signal: AbortSignal) {
  return decode(await read<Snapshot>(url(scene, scan), signal));
}

export async function sendAnswer(
  scene: string,
  scan: string,
  offer: Offer,
  choice: Choice,
  signal: AbortSignal,
) {
  const { leg, id: questionId, shown } = offer;
  const body = { leg, questionId, shown, choice } satisfies components["schemas"]["DroneAnswer"];
  const response = await fetch(url(scene, scan) + "/answer", {
    signal,
    method: "POST",
    cache: "no-store",
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new SceneError(response.status);
  const { answer, won, phoneDecided } = (await response.json()) as Receipt;
  if (
    typeof won !== "boolean" ||
    typeof phoneDecided !== "boolean" ||
    answer.questionId !== questionId ||
    answer.leg !== leg ||
    !same(answer.shown, shown) ||
    !Object.hasOwn(labels, answer.choice) ||
    (won && answer.choice !== choice)
  )
    throw Error("Invalid answer");
  return { choice: answer.choice, phoneDecided };
}
