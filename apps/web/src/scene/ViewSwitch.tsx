import { views, overlays, show } from "./views";
import type { LayerName } from "./stage";
import type { join } from "./room";
export function ViewSwitch({
  session,
  on,
  setOn,
}: {
  session: ReturnType<typeof join> | null;
  on: LayerName[];
  setOn: (value: LayerName[]) => void;
}) {
  function change(next: LayerName[]) {
    if (session) show(session, next);
    setOn(next);
  }
  const coverage = session?.view.coverage();
  return (
    <nav aria-label="View">
      <div className="segments">
        {views.map(([layer, label, Icon]) => (
          <button
            key={layer}
            data-layer={layer}
            aria-pressed={on.includes(layer)}
            title={
              layer === "Photo" && coverage
                ? "Observed · " +
                  String(coverage.frames) +
                  " frames · Inferred · " +
                  coverage.splats.toLocaleString() +
                  " splats"
                : layer
            }
            onClick={() => change([layer, ...on.filter((n) => n === "Cameras" || n === "Live")])}
          >
            <Icon />
            {label}
          </button>
        ))}
      </div>
      {overlays.map(([layer, label, Icon]) => (
        <button
          key={layer}
          aria-pressed={on.includes(layer)}
          onClick={() =>
            change(on.includes(layer) ? on.filter((n) => n !== layer) : [...on, layer])
          }
        >
          <Icon />
          {label}
        </button>
      ))}
    </nav>
  );
}
