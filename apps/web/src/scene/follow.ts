// Back to Places must stay there, even if the same phone is still scanning.
export function markVisit(id: string, scan: string) {
  const key = "scene-follow:" + id;
  if (sessionStorage.getItem(key) === scan) return false;
  sessionStorage.setItem(key, scan);
  return true;
}

/** The API sees admission before LiveKit sees the phone. Leave the slower presence
 * check independent so a cold room or older API cannot delay or break discovery. */
export function watchStarts(
  signal: AbortSignal,
  read: () => Promise<[string, string][]>,
  open: (id: string) => void,
) {
  let timer: number | undefined;
  let lastStart = Date.now();
  async function check() {
    let delay = 350;
    try {
      const newest = (await read())[0];
      if (signal.aborted) return;
      if (newest && markVisit(...newest)) {
        lastStart = Date.now();
        open(newest[0]);
      }
      if (Date.now() - lastStart >= 60000) delay = 2000;
    } catch {
      delay = 5000;
    }
    if (!signal.aborted) timer = window.setTimeout(check, delay);
  }
  signal.addEventListener("abort", () => window.clearTimeout(timer), { once: true });
  void check();
}
