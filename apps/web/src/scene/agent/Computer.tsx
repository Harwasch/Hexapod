import { useState } from "react";
import { Check, Copy, X } from "lucide-react";
import { apiBase } from "../api";
import type { Client } from "./runs";
import kit from "./kit.json";

function Snippet({ label, text }: { label: string; text: string }) {
  const [result, setResult] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setResult("Copied");
    } catch {
      setResult("Copy failed");
    }
  }

  return (
    <div className="agent-snippet">
      <div className="agent-line">
        {label}
        <button onClick={() => void copy()} aria-label={"Copy " + label}>
          <span role="status">{result}</span>
          {result === "Copied" ? <Check /> : <Copy />}
        </button>
      </div>
      <pre>{text}</pre>
    </div>
  );
}

export function Computer({
  setup,
  dismiss,
}: {
  setup: { client: Client; key: string };
  dismiss: () => void;
}) {
  const [mcp, setMcp] = useState(false);
  const claude = setup.client === "claude";
  const url = new URL(apiBase + "/mcp", location.origin).href;
  const config = claude
    ? JSON.stringify(
        {
          mcpServers: {
            worldops: {
              type: "http",
              url,
              headers: { Authorization: "Bearer ${WORLDOPS_PLACE_KEY}" },
            },
          },
        },
        null,
        2,
      )
    : `[mcp_servers.worldops]
url = "${url}"
bearer_token_env_var = "WORLDOPS_PLACE_KEY"
tool_timeout_sec = 600`;
  const commands = `python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install '${location.origin}/kit/${kit.wheel}'
export WORLDOPS_URL='${url}'
worldops pull
${claude ? "claude" : "codex -c sandbox_workspace_write.network_access=true"} 'Model this place. Follow ${claude ? "CLAUDE" : "AGENTS"}.md.'`;

  return (
    <div className="agent-ask">
      <div className="agent-line">
        {claude ? "Claude Code" : "Codex"}
        <button aria-label="Dismiss setup" onClick={dismiss}>
          <X />
        </button>
      </div>
      <Snippet label="One-time key" text={`export WORLDOPS_PLACE_KEY='${setup.key}'`} />
      <div className="segments" role="group" aria-label="Setup">
        <button aria-pressed={!mcp} onClick={() => setMcp(false)}>
          Kit
        </button>
        <button aria-pressed={mcp} onClick={() => setMcp(true)}>
          MCP
        </button>
      </div>
      {mcp ? (
        <Snippet key="mcp" label={claude ? ".mcp.json" : "~/.codex/config.toml"} text={config} />
      ) : (
        <Snippet key="kit" label="Commands" text={commands} />
      )}
    </div>
  );
}
