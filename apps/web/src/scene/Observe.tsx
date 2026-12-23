import type { Sensor } from "./room";
import "./observe.css";

export function Registration({ sensor }: { sensor: Sensor }) {
  const cal = sensor.calibration;
  const state = cal?.registration ?? (cal ? "registered" : "pending");
  return (
    <div className="registration" data-registration={state}>
      <i />
      {state}
      {sensor.bridge && cal && <span>{Math.round(cal.quality * 100)}%</span>}
      {cal?.residualPx != null && <span>{cal.residualPx.toFixed(2)} px</span>}
    </div>
  );
}
