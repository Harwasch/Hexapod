import type { Flight } from "./flight";
export const labels = { scan: "Scan it too", notNow: "Not now", dontAsk: "Don't ask" };
export type Choice = keyof typeof labels;

/** Local latch for one immutable question. The first web tap waits
 * for the phone. A response lost in transit is never auto-resubmitted. */
export class Decision {
  private deadline = Infinity;
  private checked = -Infinity;
  private sent = false;
  private winner?: { choice: Choice; phoneDecided: boolean; until: number };
  private serverTime = -Infinity;
  constructor(
    readonly id: string,
    readonly identity: string,
  ) {}
  observe(start: number, serverTime: number, expires: number) {
    if (
      !Number.isFinite(start) ||
      !Number.isFinite(serverTime) ||
      !Number.isFinite(expires) ||
      serverTime <= this.serverTime
    )
      return false;
    this.serverTime = serverTime;
    this.checked = start;
    // Charge the entire round trip to the time left. Neither retries nor
    // changes to this browser's wall clock can extend an existing deadline.
    this.deadline = Math.min(this.deadline, start + expires - serverTime);
    return true;
  }
  settle(choice: Choice, phoneDecided: boolean, now: number) {
    if (!this.winner || (phoneDecided && !this.winner.phoneDecided))
      this.winner = { choice, phoneDecided, until: phoneDecided ? now + 4400 : Infinity };
  }
  view(now: number, flight: Flight, online: boolean) {
    const seconds = Math.max(0, Math.ceil((this.deadline - now) / 1000));
    const state = flight.latest?.drone;
    const status =
      !Number.isFinite(seconds) || seconds <= 0
        ? "Expired"
        : !online
          ? "Offline"
          : now - this.checked >= 3000 ||
              now < this.checked ||
              flight.signal(now) !== "live" ||
              state?.tracking !== "locked" ||
              state.flight !== "flying"
            ? "Stale"
            : this.sent
              ? "Sending"
              : undefined;
    return {
      status,
      seconds,
      receipt: this.winner,
      hidden: this.winner ? now >= this.winner.until : now - this.deadline >= 4400,
    };
  }
  take(now: number, flight: Flight, online: boolean) {
    if (this.winner || this.view(now, flight, online).status) return false;
    this.sent = true;
    return true;
  }
  failed() {
    this.checked = -Infinity;
    this.sent = false;
  }
}
