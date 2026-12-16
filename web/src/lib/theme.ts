// Day / Night appearance for the Stillwater shell.
//
// The stylesheet already follows the operating system. This module only adds
// an explicit choice: it writes `data-theme` on <html>, which the stylesheet
// treats as authoritative, and remembers it for the next visit.
//
// A blocked localStorage is a normal browser state (private windows, strict
// policies), not an error: the choice then simply lasts for this page load.

export type Theme = "light" | "dark";

const STORAGE_KEY = "msoe.theme";

function isTheme(value: string | null): value is Theme {
  return value === "light" || value === "dark";
}

/** The stored choice, or null when the person never picked one. */
export function readStoredTheme(): Theme | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return isTheme(raw) ? raw : null;
  } catch {
    return null;
  }
}

/** The theme currently painted, resolved from the attribute then the system. */
export function currentTheme(): Theme {
  const attr = document.documentElement.dataset.theme;
  if (isTheme(attr ?? null)) return attr as Theme;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

/**
 * Paint a theme. `null` hands control back to the operating system, which is
 * what a first-time visitor gets.
 */
export function applyTheme(theme: Theme | null): void {
  if (theme) {
    document.documentElement.dataset.theme = theme;
  } else {
    delete document.documentElement.dataset.theme;
  }
  try {
    if (theme) window.localStorage.setItem(STORAGE_KEY, theme);
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Blocked storage: the theme still applies for this session.
  }
}

/** Flip to the other theme and return the new one. */
export function toggleTheme(): Theme {
  const next: Theme = currentTheme() === "dark" ? "light" : "dark";
  applyTheme(next);
  return next;
}

/** Apply the remembered choice before first paint. */
export function restoreTheme(): void {
  applyTheme(readStoredTheme());
}
