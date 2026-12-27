import { useSettings } from "@/state/settings";

const styles = [
  ["map", "Map"],
  ["blender", "Blender"],
] as const;

/** How dragging moves the 3D, for this browser. */
export function NavigationChoice() {
  const style = useSettings((s) => s.navigation);
  const set = useSettings((s) => s.set);
  return (
    <div className="navigation-choice" role="group" aria-label="Navigation">
      <span>Navigation</span>
      <div className="segments">
        {styles.map(([value, label]) => (
          <button
            key={value}
            aria-pressed={style === value}
            onClick={() => set({ navigation: value })}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  );
}
