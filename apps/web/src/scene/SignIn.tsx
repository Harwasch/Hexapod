import type { components } from "@twin/contracts";
import { useEffect, useState } from "react";
import { QrCode, RotateCw, Smartphone } from "lucide-react";
import { useSettings } from "@/state/settings";
import { browserPairing, clock, left, qrImage, type Challenge } from "./pairing";

function remember(token: unknown, retry: () => void) {
  if (typeof token !== "string" || !token.trim()) return false;
  useSettings.getState().set({ writeToken: token.trim() });
  retry();
  return true;
}

function BrowserCode({ retry }: { retry: () => void }) {
  const [value, setValue] = useState<Challenge>();
  const [failed, setFailed] = useState(false);
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let countdown: number | undefined;
    async function start() {
      const challenge = (await (await browserPairing(signal)).json()) as Challenge;
      if (signal.aborted) return;
      if (!challenge.code || !challenge.pollToken || !challenge.qrSvg || !left(challenge))
        throw Error();
      setValue(challenge);
      setSeconds(left(challenge));
      countdown = window.setInterval(() => {
        const remaining = left(challenge);
        setSeconds(remaining);
        if (!remaining) {
          window.clearInterval(countdown);
          controller.abort();
          window.clearTimeout(timer);
          setFailed(true);
        }
      }, 1000);
      async function poll() {
        const response = await browserPairing(signal, challenge.pollToken);
        if (signal.aborted) return;
        if (response.status === 202) return schedule();
        if (response.status !== 200 || !left(challenge)) throw Error();
        const result = (await response.json()) as components["schemas"]["BrowserToken"];
        if (!signal.aborted && !remember(result.token, retry)) throw Error();
      }
      function schedule() {
        timer = window.setTimeout(() => void poll().catch(fail), 1500);
      }
      schedule();
    }
    function fail() {
      window.clearInterval(countdown);
      if (!signal.aborted) setFailed(true);
    }
    void start().catch(fail);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      window.clearInterval(countdown);
    };
  }, [retry]);
  if (failed)
    return (
      <button className="retry-code" onClick={retry}>
        <RotateCw />
        Retry
      </button>
    );
  if (!value) return <QrCode aria-label="Connecting" />;
  return (
    <>
      <img className="pair-qr" src={qrImage(value.qrSvg)} alt="Sign in with iPhone" />
      <div className="pair-meta">
        <Smartphone />
        <code>{value.code}</code>
        <time>{clock(seconds)}</time>
      </div>
    </>
  );
}

export function SignIn({ retry }: { retry: () => void }) {
  const [manual, setManual] = useState(() => new URLSearchParams(location.search).has("token"));
  return (
    <section className="scene-prompt sign-in">
      <h1>Sign in</h1>
      {manual ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            remember(new FormData(event.currentTarget).get("token"), retry);
          }}
        >
          <input
            aria-label="Write token"
            type="password"
            name="token"
            autoComplete="off"
            required
          />
          <button>Connect</button>
        </form>
      ) : (
        <BrowserCode retry={retry} />
      )}
      <button className="sign-method" onClick={() => setManual(!manual)}>
        {manual ? "Use phone" : "Use token"}
      </button>
    </section>
  );
}
