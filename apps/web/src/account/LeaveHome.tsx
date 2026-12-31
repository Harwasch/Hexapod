import { useAction } from "./actions";
import type { Workspace } from "./Organization";

export function LeaveHome({ workspace, owners }: { workspace: Workspace; owners?: number }) {
  const act = useAction();
  const { profile, api, select, allowed } = workspace;
  const org = profile.organization;
  const home = profile.homeOrganizationId;
  if (
    org.kind !== "personal" ||
    !home ||
    org.id === home ||
    allowed.team !== (owners !== undefined) ||
    (org.role === "owner" && (owners ?? 0) < 2)
  )
    return null;
  return (
    <button
      onClick={() =>
        act({
          confirm: "Leave " + org.name + "?",
          label: "Leave",
          run: async () => {
            await api.leave();
            await select(home);
          },
        })
      }
    >
      Leave team
    </button>
  );
}
