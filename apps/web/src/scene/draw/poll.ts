/** A room hint can only shorten the wait for the current job's next read. */
export class DrawPoll {
  private online = false;
  private nextNotice = 0;
  private waiting?: { read: () => void; schedule: () => void };

  setOnline(online: boolean) {
    if (online === this.online) return;
    this.online = online;
    this.waiting?.schedule();
  }

  settled() {
    const now = performance.now();
    if (!this.waiting || now < this.nextNotice) return;
    this.nextNotice = now + 1000;
    this.waiting.read();
  }

  wait(signal: AbortSignal) {
    return new Promise<void>((resolve) => {
      signal.throwIfAborted();
      const start = performance.now();
      let timer: ReturnType<typeof setTimeout>;
      const read = () => {
        clearTimeout(timer);
        signal.removeEventListener("abort", read);
        this.waiting = undefined;
        resolve();
      };
      const schedule = () => {
        clearTimeout(timer);
        const delay = this.online ? 4000 : 1500;
        timer = setTimeout(read, Math.max(0, start + delay - performance.now()));
      };
      this.waiting = { read, schedule };
      signal.addEventListener("abort", read);
      schedule();
    });
  }
}
