import { Component, type ReactNode } from "react";
import { ArrowLeft, MonitorX } from "lucide-react";

/** WebGL2 is what the place view draws with: every current desktop browser and iOS 15+. */
export function has3D() {
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2");
    const ok = !!gl;
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
    return ok;
  } catch {
    return false;
  }
}

export function No3D() {
  return (
    <div className="scene-prompt" role="alert">
      <h1>
        <MonitorX />
        3D unavailable
      </h1>
      <a href="scene.html">
        <ArrowLeft />
        Places
      </a>
    </div>
  );
}

/** A view that throws while it starts (no GPU context, a driver crash) shows No3D, not a blank page. */
export class ViewBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  override componentDidCatch(error: unknown) {
    console.error("Place view failed", error);
  }
  override render() {
    return this.state.failed ? <No3D /> : this.props.children;
  }
}
