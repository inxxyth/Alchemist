// `/chat` — the standalone default. Same components as the plugin, no
// Workbench tab and no host chrome.
import { AgentShell } from "../components/agent/AgentShell";

export function Chat() {
  return <AgentShell variant="chat" />;
}
