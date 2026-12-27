import { useCallback, useEffect, useState } from "react";
import { Camera, QrCode, RotateCw } from "lucide-react";
import type { components } from "@twin/contracts";
import { cameraPath, sceneHeaders } from "./api";
import { qrImage } from "./pairing";

type Link = components["schemas"]["BrowserCameraLink"];

/** A code any phone's own camera app reads: it opens the camera page, with no sign-in. */
export function BrowserCamera({ id }: { id: string }) {
  const [link, setLink] = useState<Link>();
  const [busy, setBusy] = useState(false);
  const renew = useCallback(async () => {
    setBusy(true);
    try {
      const response = await fetch(cameraPath(id) + "/link", {
        method: "POST",
        cache: "no-store",
        headers: sceneHeaders(),
      });
      setLink(response.ok ? ((await response.json()) as Link) : undefined);
    } catch {
      setLink(undefined);
    } finally {
      setBusy(false);
    }
  }, [id]);
  useEffect(() => {
    void Promise.resolve().then(renew);
  }, [renew]);
  useEffect(() => {
    if (!link) return;
    const left = Date.parse(link.expiresAt) - Date.now();
    const timer = window.setTimeout(() => setLink(undefined), Math.max(0, left));
    return () => window.clearTimeout(timer);
  }, [link]);
  return (
    <section className="pair-code large" aria-label="Browser camera">
      {link ? (
        <img className="pair-qr" alt="Camera page QR code" src={qrImage(link.qrSvg)} />
      ) : (
        <div className="pair-qr empty">
          <QrCode />
        </div>
      )}
      <div className="pair-meta">
        <a className="button" href={"camera.html#" + encodeURIComponent(id)}>
          <Camera />
          This device
        </a>
        <button aria-label="New code" title="New code" disabled={busy} onClick={() => void renew()}>
          <RotateCw />
        </button>
      </div>
    </section>
  );
}
