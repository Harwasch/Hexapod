const rights =
  import.meta.env.VITE_ORGANIZATIONS === "true" && import.meta.env.VITE_DATA_EXPORT === "true";
let accepted = false;

export function recordingHeaders(): Record<string, string> {
  if (!rights) return {};
  const version = import.meta.env.VITE_RECORDING_VERSION as string | undefined;
  if (!version || (!accepted && !window.confirm("Allow recording?")))
    throw Error("Recording declined");
  accepted = true;
  return { "X-Recording-Consent": version };
}

type Provider = "provider" | "openai" | "drawProvider";
type Choices = Partial<Record<Provider, { name: string; enabled: boolean } | null>>;

export async function chooseProviders(
  data: Choices,
  types: Provider[],
  save: (type: Provider) => Promise<void>,
  ask: (question: string) => boolean,
) {
  for (const type of types) {
    const choice = data[type];
    if (choice && !choice.enabled && ask("Allow " + choice.name + "?")) await save(type);
  }
}

export async function consent(types: Provider[] | "recording") {
  if (!rights) return;
  const { customerToken, accountReady } = await import("../scene/account");
  await accountReady();
  const { client } = await import("./api");
  const api = client(customerToken());
  const data = await api.privacy();
  if (types === "recording") {
    if (!data.recording) {
      if (!window.confirm("Allow recording?")) throw Error("Recording declined");
      await api.choice({ type: "recording", enabled: true });
    }
    accepted = true;
    return;
  }
  await chooseProviders(
    data,
    types,
    (type) => api.choice({ type, enabled: true }),
    (question) => window.confirm(question),
  );
}
