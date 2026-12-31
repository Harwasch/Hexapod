import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, ChevronRight, Drone, RefreshCw } from "lucide-react";
import type { components } from "@twin/contracts";
import { read, sceneBase, sceneHeaders } from "../api";
import { same } from "../same";
import type { Sensor } from "../room";
import { uncertainty, validOutline } from "./areas";

type Review = components["schemas"]["OutlineReview"];
type Proposal = Review["shown"];

function valid(plan: Review) {
  const { shown, candidates } = plan;
  return (
    !!plan.revision &&
    candidates.length > 0 &&
    candidates.every(validOutline) &&
    Number.isFinite(plan.heightLimit) &&
    plan.heightLimit > 0 &&
    shown.heightLimit > 0 &&
    shown.heightLimit <= plan.heightLimit &&
    shown.scan.every(validOutline) &&
    shown.avoid.every(validOutline) &&
    [...shown.scan, ...shown.avoid].every((a) => candidates.some((c) => c.id === a.id)) &&
    same(
      shown.order,
      shown.scan.map((a) => a.id),
    )
  );
}

function MapPreview({ plan, review }: { plan: Review; review: boolean }) {
  const { candidates, shown } = plan;
  const areas = [
    ...candidates.map((a) => ({ a, kind: "held" })),
    ...(review ? shown.scan.map((a) => ({ a, kind: "scan" })) : []),
    ...(review ? shown.avoid.map((a) => ({ a, kind: "avoid" })) : []),
  ];
  const points = areas.flatMap(({ a }) => a.outline);
  const xs = points.map((p) => Number(p[0])),
    zs = points.map((p) => Number(p[1]));
  const x = Math.min(...xs),
    z = Math.min(...zs);
  const w = Math.max(...xs) - x,
    h = Math.max(...zs) - z;
  return (
    <svg className="plan-map" viewBox={[x, z, w, h].join(" ")} role="img" aria-label="Scan outline">
      {areas.map(({ a, kind }) => (
        <polygon
          key={kind + a.id}
          data-kind={kind}
          vectorEffect="non-scaling-stroke"
          points={a.outline.map((p) => p.join(",")).join(" ")}
        >
          <title>{a.name}</title>
        </polygon>
      ))}
    </svg>
  );
}

async function post<T>(url: string, body: object, signal: AbortSignal) {
  const response = await fetch(url, {
    method: "POST",
    signal,
    cache: "no-store",
    headers: { ...sceneHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw Error("Plan unavailable");
  return (await response.json()) as T;
}

function Plan({
  scene,
  scan,
  sensor,
  close,
}: {
  scene: string;
  scan: string;
  sensor: Sensor;
  close: () => void;
}) {
  const base = sceneBase(scene) + "/mission";
  const url = base + "/" + encodeURIComponent(scan) + "/outline";
  const [plan, setPlan] = useState<Review>();
  const [retry, refresh] = useState(0);
  const [words, setWords] = useState("");
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void read<Review | null>(url, AbortSignal.any([signal, AbortSignal.timeout(8000)]))
      .then((value) => {
        if (signal.aborted) return;
        if (!value || !valid(value)) return setMessage("Waiting for outline");
        setPlan(value);
        setReview(!!value.reviewed);
      })
      .catch(() => {
        if (!signal.aborted) setMessage("Unavailable");
      });
    return () => {
      controller.abort();
      pending.current?.abort();
    };
  }, [url, retry]);

  async function submit() {
    if (!plan || pending.current || (!review && !words.trim())) return;
    const controller = new AbortController();
    pending.current = controller;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]);
    setBusy(true);
    setMessage("");
    try {
      if (review) {
        const { revision, shown } = plan;
        const accepted = await post<Review>(url, { revision, shown }, signal);
        if (!accepted.reviewed || !same(accepted, { ...plan, reviewed: true })) throw Error();
        setPlan(accepted);
      } else {
        const { candidates, phoneNorth, heightLimit } = plan;
        const body = {
          scanId: scan,
          instruction: words.trim(),
          candidates,
          phoneNorth,
          heightLimit,
        } satisfies components["schemas"]["GuideRequest"];
        const shown = await post<Proposal>(base, body, signal);
        if (shown.question) return setMessage(shown.question);
        const saved = await read<Review>(url, signal);
        if (
          !valid(saved) ||
          !shown.scan.length ||
          !same(shown, saved.shown) ||
          !same(candidates, saved.candidates) ||
          saved.reviewed
        )
          throw Error();
        setPlan(saved);
        setReview(true);
      }
    } catch {
      setMessage(review ? "Outline changed or unavailable" : "Plan unavailable");
      if (review) setPlan(undefined);
      setReview(false);
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }
  return (
    <div className="new-place-dialog flight-plan">
      <div className="flight-device">
        <Drone />
        {sensor.name}
        {sensor.simulated && <small>Simulated</small>}
      </div>
      {plan && <MapPreview plan={plan} review={review} />}
      {message && <div role="status">{message}</div>}
      {plan &&
        (review ? (
          <>
            <div className="plan-areas">
              {[...plan.shown.scan, ...plan.shown.avoid].map((a) => (
                <div key={a.id}>
                  {plan.shown.avoid.includes(a) && "Avoid · "}
                  <bdi>{a.name}</bdi>
                  <span>
                    {uncertainty(a.error)}
                    {a.floor != null && a.ceiling != null && ` · ${a.floor}–${a.ceiling} m`}
                  </span>
                </div>
              ))}
              <div>
                Height limit <span>{plan.shown.heightLimit} m</span>
              </div>
            </div>
            {plan.reviewed ? (
              <footer>
                <span role="status">
                  <Check /> Confirmed
                </span>
                <button className="primary" onClick={close}>
                  View place
                </button>
              </footer>
            ) : (
              <footer>
                <button disabled={busy} onClick={() => setReview(false)}>
                  Edit
                </button>
                <button className="primary" disabled={busy} onClick={() => void submit()}>
                  Confirm outline
                </button>
              </footer>
            )}
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submit();
            }}
          >
            <input
              aria-label="What to scan"
              placeholder="What to scan"
              maxLength={800}
              value={words}
              disabled={busy}
              onChange={(e) => setWords(e.target.value)}
            />
            <button type="submit" disabled={busy || !words.trim()} className="primary">
              {busy ? "Planning" : "Review outline"}
              <ArrowRight />
            </button>
          </form>
        ))}
      {!plan && message && (
        <button
          onClick={() => {
            setMessage("");
            refresh((n) => n + 1);
          }}
        >
          <RefreshCw />
          Refresh
        </button>
      )}
    </div>
  );
}

export default function Setup({
  scene,
  drones,
  close,
}: {
  scene: string;
  drones: Sensor[];
  close: () => void;
}) {
  const [picked, pick] = useState<string>();
  const active = drones.filter((s) => s.drone?.scan);
  const selected = active.find((s) => s.drone?.scan === picked);
  if (selected?.drone?.scan)
    return (
      <Plan key={picked} scene={scene} scan={selected.drone.scan} sensor={selected} close={close} />
    );
  return (
    <div className="flight-devices">
      {!active.length && (
        <div role="status" className="flight-device">
          <Drone />
          Waiting for drone
        </div>
      )}
      {active.map((s) => (
        <button className="flight-device" key={s.id} onClick={() => pick(s.drone?.scan)}>
          <Drone />
          {s.name}
          {s.simulated && <small>Simulated</small>}
          <ChevronRight />
        </button>
      ))}
    </div>
  );
}
