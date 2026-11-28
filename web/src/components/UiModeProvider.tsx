import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { parseUiMode, type UiMode } from "../lib/uiMode";

/**
 * Simple / Expert is a presentation preference, never a permission.
 *
 * Simple is the default for a tired front-office or teacher user: human
 * labels, summaries and evidence one click away. Expert reveals raw tool
 * names, IDs, hashes, selectors and JSON. The preference is in-memory only:
 * the security suite forbids browser storage, and it carries no authority.
 */
export type { UiMode };

function initialMode(): UiMode {
  return parseUiMode(
    typeof window === "undefined"
      ? null
      : new URLSearchParams(window.location.search).get("ui"),
  );
}

interface UiModeContextValue {
  mode: UiMode;
  expert: boolean;
  setMode: (mode: UiMode) => void;
  toggle: () => void;
}

const UiModeContext = createContext<UiModeContextValue | null>(null);

export function UiModeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<UiMode>(initialMode);

  const setMode = useCallback((next: UiMode) => {
    setModeState(next);
  }, []);

  const value = useMemo<UiModeContextValue>(
    () => ({
      mode,
      expert: mode === "expert",
      setMode,
      toggle: () => setMode(mode === "expert" ? "simple" : "expert"),
    }),
    [mode, setMode],
  );

  return (
    <UiModeContext.Provider value={value}>{children}</UiModeContext.Provider>
  );
}

export function useUiMode(): UiModeContextValue {
  const value = useContext(UiModeContext);
  if (!value) {
    throw new Error("useUiMode must be used inside UiModeProvider");
  }
  return value;
}
