import { type ReactNode, useCallback, useEffect, useState } from "react";
import { Camera, QrCode, RotateCw } from "lucide-react";
import type { components } from "@twin/contracts";
import { cameraPath, sceneHeaders } from "./api";
import { qrImage } from "./pairing";

type Link = components["schemas"]["BrowserCameraLink"];
/** A page left open stops asking for fresh codes after this many: two hours. */
const RENEWALS = 12;

/** One code for any phone: it opens the iPhone app where that is installed, else the scan page
 * in the phone's own browser, with no sign-in. The typed code is for the app. */
export function PhoneCode({
  id,
  thisDevice = false,
  unavailable,
}: {
  id: string;
  thisDevice?: boolean;
  unavailable?: ReactNode;
}) {
  const [link, setLink] = useState<Link>();
  const [state, setState] = useState<"busy" | "idle" | "failed">("busy");
  const [renewals, setRenewals] = useState(0);
  const renew = useCallback(async () => {
    setState("busy");
    try {
      const response = await fetch(cameraPath(id) + "/link", {
        method: "POST",
        cache: "no-store",
        headers: sceneHeaders(),
      });
      if (!response.ok) throw Error();
      const next = (await response.json()) as Link;
      if (!next.qrSvg) throw Error();
      setLink(next);
      setState("idle");
    } catch {
      setLink(undefined);
      setState("failed");
    }
  }, [id]);
  useEffect(() => {
    void Promise.resolve().then(renew);
  }, [renew]);
  // A code that ran out is replaced while someone can see it.
  useEffect(() => {
    if (!link) return;
    let timer = 0;
    const next = () => {
      window.clearTimeout(timer);
      if (document.hidden) return;
      const left = Date.parse(link.expiresAt) - Date.now() - 5000;
      timer = window.setTimeout(
        () => {
          if (renewals >= RENEWALS) return setLink(undefined);
          setRenewals(renewals + 1);
          void renew();
        },
        Math.max(0, left),
      );
    };
    next();
    document.addEventListener("visibilitychange", next);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", next);
    };
  }, [link, renew, renewals]);
  if (unavailable && !link) return state === "busy" ? null : unavailable;
  return (
    <section className="pair-code large" aria-label="Scan with phone">
      {link ? (
        <img
          className="pair-qr"
          alt="QR code to scan with your phone"
          data-testid="phone-qr"
          src={qrImage(link.qrSvg)}
        />
      ) : (
        <button
          className="pair-qr empty"
          aria-label="New code"
          title="New code"
          disabled={state === "busy"}
          onClick={() => {
            setRenewals(0);
            void renew();
          }}
        >
          {state === "busy" ? <QrCode /> : <RotateCw />}
        </button>
      )}
      {(!!link?.code || thisDevice) && (
        <div className="pair-meta">
          {link?.code && <code data-testid="pair-code">{link.code}</code>}
          {thisDevice && (
            <a
              className="button"
              title="This device"
              href={"camera.html#" + encodeURIComponent(id)}
            >
              <Camera />
              Use this camera
            </a>
          )}
        </div>
      )}
    </section>
  );
}
