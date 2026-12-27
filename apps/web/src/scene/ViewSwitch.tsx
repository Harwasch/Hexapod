import { views, layersFor, show, viewOf } from "./views";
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
  const current = viewOf(on);
  return (
    <nav aria-label="View">
      <div className="segments" role="radiogroup" aria-label="View">
        {views.map(([layer, label, Icon]) => (
          <button
            key={layer}
            role="radio"
            data-layer={layer}
            aria-checked={current === layer}
            aria-pressed={current === layer}
            onClick={() => {
              const next = layersFor(layer);
              if (session) show(session, next);
              setOn(next);
            }}
          >
            <Icon />
            {label}
          </button>
        ))}
      </div>
    </nav>
  );
}
