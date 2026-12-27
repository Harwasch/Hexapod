import { afterEach, expect, test, vi } from "vitest";
import { useSettings } from "@/state/settings";
import {
  AgentConflict,
  compareVersion,
  editVersion,
  failure,
  getAgentEnabled,
  getAgentStatus,
  getObjectMesh,
  restoreVersion,
  runSimulator,
  sceneBase,
  setAgentEnabled,
} from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("the place switch authenticates reads and sends a literal false by PUT", async () => {
  const token = crypto.randomUUID();
  vi.spyOn(useSettings, "getState").mockReturnValue({
    ...useSettings.getState(),
    writeToken: token,
  });
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ enabled: true }))
    .mockResolvedValueOnce(Response.json({ enabled: false }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }));
  vi.stubGlobal("fetch", request);
  const url = sceneBase("my/place") + "/agent/enabled";
  const headers = { Authorization: "Bearer " + token };
  const { signal } = new AbortController();
  expect(await getAgentEnabled("my/place", signal)).toEqual({ enabled: true });
  expect(request).toHaveBeenCalledWith(url, { signal, headers, cache: "no-store" });
  expect(await setAgentEnabled("my/place", false, signal)).toEqual({ enabled: false });
  expect(request).toHaveBeenCalledWith(url, {
    method: "PUT",
    signal,
    headers: { ...headers, "Content-Type": "application/json" },
    body: '{"enabled":false}',
  });
  expect(await setAgentEnabled("my/place", true).catch(failure)).toBe("token");
  request.mockResolvedValueOnce(Response.json({ enabled: true }));
  await setAgentEnabled("my/place", true, signal, "simulator");
  expect((request.mock.lastCall?.[1] as RequestInit).body).toBe(
    '{"enabled":true,"source":"simulator"}',
  );
});

test("the Simulator calls run, page, compare, edit and restore on the place's agent", async () => {
  const request = vi
    .fn()
    .mockImplementation(() => Promise.resolve(Response.json({ ok: true })))
    .mockResolvedValueOnce(Response.json({ code: "stale_version" }, { status: 409 }));
  vi.stubGlobal("fetch", request);
  const agent = sceneBase("p") + "/agent";
  const { signal } = new AbortController();
  const edit = { id: "lamp", pose: [1, 0, 0, 0, 0, 0, 1], hidden: true };
  const stale = await editVersion("p", 3, [edit]).catch((e: unknown) => e);
  expect(stale).toBeInstanceOf(AgentConflict);
  expect((stale as AgentConflict).code).toBe("stale_version");
  expect(failure(stale)).toBe("offline");
  expect(request).toHaveBeenLastCalledWith(agent + "/versions/3/edits", {
    method: "POST",
    signal: undefined,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ edits: [edit] }),
  });
  await restoreVersion("p", 2);
  expect(request.mock.lastCall?.[0]).toBe(agent + "/versions/2/restore");
  await runSimulator("p");
  expect(request.mock.lastCall?.[0]).toBe(agent + "/tasks");
  expect((request.mock.lastCall?.[1] as RequestInit).body).toBe('{"source":"simulator"}');
  await getAgentStatus("p", signal, 120);
  expect(request.mock.lastCall?.[0]).toBe(agent + "?stepsBefore=120");
  await getAgentStatus("p", signal);
  expect(request.mock.lastCall?.[0]).toBe(agent);
  await compareVersion("p", 4, signal);
  expect(request.mock.lastCall?.[0]).toBe(agent + "/versions/4/compare");
});

test("object meshes come back as triangles-v1 or GLB by content type", async () => {
  const request = vi
    .fn()
    .mockResolvedValueOnce(new Response(new Uint8Array(48)))
    .mockResolvedValueOnce(
      new Response(new Uint8Array(12), { headers: { "Content-Type": "model/gltf-binary" } }),
    )
    .mockResolvedValueOnce(new Response(null, { status: 403 }));
  vi.stubGlobal("fetch", request);
  const versions = sceneBase("p") + "/agent/versions";
  const { signal } = new AbortController();
  const flat = await getObjectMesh("p", 2, "desk chair", signal);
  expect(flat.format).toBe("triangles-v1");
  expect(flat.data.byteLength).toBe(48);
  expect(request.mock.lastCall?.[0]).toBe(versions + "/2/elements/desk%20chair/mesh");
  const glb = await getObjectMesh("p", 2, "wall", signal, "glb");
  expect(glb.format).toBe("glb");
  expect(request.mock.lastCall?.[0]).toBe(versions + "/2/elements/wall/mesh?format=glb");
  expect(await getObjectMesh("p", 2, "wall", signal).catch(failure)).toBe("token");
  request.mockResolvedValueOnce(Response.json({}));
  await editVersion("p", 2, [{ id: "wall", movable: false, class: "door" }]);
  expect((request.mock.lastCall?.[1] as RequestInit).body).toBe(
    '{"edits":[{"id":"wall","movable":false,"class":"door"}]}',
  );
});
