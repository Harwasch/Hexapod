import { useCallback, useEffect, useMemo, useState } from "react";
import { failure, setPlaceKey, type Failure } from "@/scene/api";
import GuestView from "@/scene/GuestView";
import { DAY_MS, guestOf, keepGuest, type Guest } from "@/scene/guest";
import { openSnapshot } from "@/scene/prefetch";
import type { Snapshot } from "@/scene/store";
import type { Access } from "./access";

/** What a visit's scan became, on the phone that made it. A chunk of its own: three.js and
 * the sign-in load while the person is still walking. */
export default function AfterScan({
  access,
  guest,
  still,
  poses,
  sent,
  finish,
}: {
  access: Access;
  guest: boolean;
  still: string;
  poses: number[][];
  sent: number | null;
  finish: () => Promise<void>;
}) {
  const [mine] = useState<Guest | null>(() => {
    setPlaceKey(access.key ?? "");
    if (!guest || !access.key) return null;
    const kept = guestOf(access.placeId);
    if (kept) return kept;
    // Joined by the code on another screen: this phone may save the scan as well.
    const own = { placeId: access.placeId, key: access.key, until: Date.now() + DAY_MS };
    keepGuest(own);
    return own;
  });
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [attempt, setAttempt] = useState(0);
  const lost = useCallback(
    (reason: Failure) => {
      // Saved from the other screen meanwhile: it opens for whoever is signed in.
      if (reason === "token") location.replace("/scene.html#" + encodeURIComponent(access.placeId));
    },
    [access.placeId],
  );
  useEffect(() => {
    const controller = new AbortController();
    let timer = 0;
    openSnapshot(access.placeId, controller.signal)
      .then(setSnapshot)
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        if (failure(reason) === "token") return lost("token");
        timer = window.setTimeout(() => setAttempt(attempt + 1), 3000);
      });
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [access.placeId, attempt, lost]);
  const sending = useMemo(() => ({ fraction: sent ?? 1, finish, poses }), [sent, finish, poses]);
  if (!snapshot) return <div className="cap">{still && <img src={still} alt="" />}</div>;
  return (
    <GuestView initial={snapshot} guest={mine} still={still} sending={sending} onFailure={lost} />
  );
}
