import type { Sensor } from "./room";
import "./observe.css";

export function Registration({ sensor }: { sensor: Sensor }) {
  const cal = sensor.calibration;
  const state = cal?.registration ?? (cal ? "registered" : "pending");
  const manual = cal?.method === "manual";
  return (
    <div className="registration" data-registration={state}>
      <i />
      {manual ? "Placed" : state === "lost" ? "Not sure" : state}
      {cal && !manual && (!!sensor.bridge || cal.method.startsWith("T2/")) && (
        <span>{Math.round(cal.quality * 100)}%</span>
      )}
      {cal?.residualPx != null && <span>{cal.residualPx.toFixed(2)} px</span>}
      {cal?.reason && <span>{cal.reason}</span>}
    </div>
  );
}
