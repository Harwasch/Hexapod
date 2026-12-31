const rights =
  import.meta.env.VITE_ORGANIZATIONS === "true" && import.meta.env.VITE_DATA_EXPORT === "true";
let accepted: string | undefined;

export function recordingHeaders(): Record<string, string> {
  if (!rights) return {};
  if (!accepted) throw Error("Recording declined");
  return { "X-Recording-Consent": accepted };
}

export async function guestRecording(): Promise<Record<string, string>> {
  if (!rights) return {};
  const response = await fetch(
    (import.meta.env.VITE_API_BASE_URL ?? "") + "/api/v1/privacy/capabilities",
    {
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
    },
  );
  if (!response.ok) throw Error("Recording unavailable");
  const data = (await response.json()) as { versions?: { recording?: unknown } };
  const version = data.versions?.recording;
  if (
    typeof version !== "string" ||
    !version ||
    (accepted !== version && !window.confirm("Allow recording?"))
  )
    throw Error("Recording declined");
  accepted = version;
  return recordingHeaders();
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
      await api.choice({ type: "recording", version: data.versions.recording, enabled: true });
    }
    accepted = data.versions.recording;
    return;
  }
  await chooseProviders(
    data,
    types,
    (type) => api.choice({ type, version: data.versions[type], enabled: true }),
    (question) => window.confirm(question),
  );
}
