import { Component, type ReactNode } from "react";
import { ArrowLeft, MonitorX } from "lucide-react";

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
