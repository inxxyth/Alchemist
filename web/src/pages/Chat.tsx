// `/chat` — the standalone default. Same components as the plugin, no
// Workbench tab and no host chrome.
import { PluginShell } from "../components/plugin/PluginShell";

export function Chat() {
  return <PluginShell variant="chat" />;
}
