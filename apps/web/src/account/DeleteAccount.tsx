import { useState } from "react";
import { ownsFounder, signOut } from "../scene/account";
import { useAction, field } from "./actions";
import { Form } from "./Controls";
import type { Schema } from "./access";
import type { Workspace } from "./Organization";

export function DeleteAccount({
  workspace,
  signIn,
  impact,
}: {
  workspace: Workspace;
  signIn: () => void;
  impact?: string[];
}) {
  const [teams, setTeams] = useState<Schema["TeamDecision"][]>([]);
  const act = useAction();
  const home = workspace.profile.homeOrganizationId;
  if (!home || ownsFounder()) return null;
  function request(choices: Schema["DeletePerson"]["teams"]) {
    act({
      confirm: "Delete account?",
      label: "Delete account",
      impact: [
        ...(impact ?? [
          "Your personal places and recordings",
          "Your sign-in and profile",
          "Erased after 7 days",
        ]),
        ...teams.map(
          (t, i) => t.name + " · " + (choices?.[i]?.action === "delete" ? "Delete" : "Transfer"),
        ),
      ],
      signIn,
      async run() {
        const required = await workspace.api.deletePerson(home, choices);
        if (required) {
          setTeams(required);
          return;
        }
        try {
          await signOut();
        } finally {
          location.replace("/scene.html");
        }
      },
      after: () => undefined,
    });
  }
  if (!teams.length) return <button onClick={() => request(undefined)}>Delete account</button>;
  return (
    <Form
      submit={(data) =>
        request(
          teams.map((t) => {
            const selected = field(data, t.organizationId);
            return selected === "delete"
              ? { organizationId: t.organizationId, action: "delete" }
              : { organizationId: t.organizationId, action: "transfer", personId: selected };
          }),
        )
      }
    >
      {teams.map((team) => (
        <label key={team.organizationId}>
          {team.name}
          <select
            key={team.members.map((m) => m.personId).join(",")}
            name={team.organizationId}
            required
            defaultValue=""
          >
            <option value="">Choose new Owner</option>
            {team.members.map((m) => (
              <option key={m.personId} value={m.personId}>
                {m.name || m.email}
              </option>
            ))}
            <option value="delete">Delete team</option>
          </select>
        </label>
      ))}
      <button type="button" onClick={() => setTeams([])}>
        Cancel
      </button>
      <button>Continue</button>
    </Form>
  );
}
