// `/plugin` — the embedded shell. The host SIS renders this in an iframe with
// `?embed=1`; the Layout drops its own chrome and the shell stays the same.
import { PluginShell } from "../components/plugin/PluginShell";

export function Plugin() {
  return <PluginShell variant="plugin" />;
}
