// Alan browser-extension fallback (ALAN-1 Day 18, PLAN §2.2).
//
// Purpose: a school whose SIS sends X-Frame-Options / a restrictive CSP can
// still give staff Alan. The extension opens the **standalone** surface in a
// side window. It deliberately does not read a page, inject a script, carry a
// launch token or call the launch endpoint: authentication stays on the one
// signed-launch path the school already uses. There is no second auth path,
// no host source is bundled, and no server code ships in the extension.
//
// Configure the deployment base (our origin) once:
//   chrome.storage.local.set({ alanBase: "https://alchemist.example" })
// Default is the local demo. The value is validated before use.

const DEFAULT_BASE = "http://127.0.0.1:8000";

function normaliseBase(value) {
  if (typeof value !== "string") return DEFAULT_BASE;
  const text = value.trim().replace(/\/+$/, "");
  if (!/^https?:\/\/[A-Za-z0-9.-]+(?::[0-9]{1,5})?$/.test(text)) {
    return DEFAULT_BASE;
  }
  return text;
}

chrome.action.onClicked.addListener(async () => {
  const stored = await chrome.storage.local.get({ alanBase: DEFAULT_BASE });
  const base = normaliseBase(stored.alanBase);
  // Standalone `/chat`: no host chrome, no Workbench tab, no token in the URL.
  await chrome.windows.create({
    url: `${base}/app/chat`,
    type: "popup",
    width: 480,
    height: 760,
  });
});
