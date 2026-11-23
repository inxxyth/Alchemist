# Alan extension fallback (ALAN-1 Day 18)

For a school whose SIS sends `X-Frame-Options` or a CSP that refuses framing,
the embedded plugin cannot load. This extension is the minimal fallback: it
opens the **standalone** Alan surface (`/app/chat`) in a side window.

## What it does

- A toolbar click opens `/app/chat` at the configured deployment origin.
- It reads nothing from the host page, injects no script, and carries no
  launch token, role, tenant or permission.
- Authentication stays on the existing signed-launch path. There is **no
  second auth path** and no token in a URL, storage, log or screenshot.
- No Alchemist source, source map or server code is copied into the extension
  or into the host SIS. The extension loads the app from our origin.

## Install (unpacked, demo)

1. Open `chrome://extensions` (or `edge://extensions`).
2. Enable Developer mode → **Load unpacked** → select this `extension/` folder.
3. Set the origin once, in the extension's service-worker console:

   ```js
   chrome.storage.local.set({ alanBase: "http://127.0.0.1:8000" })
   ```

4. Sign in once through the school's normal launch path; the window uses the
   resulting session.

## Status: BLOCKED for runtime proof

The code is shipped and statically validated (`test_alan_host.py` parses the
manifest, asserts MV3, the absence of host permissions/content scripts/`eval`,
and that the only URL is the validated deployment base). It is **not** proven
end-to-end in this environment because the exact inputs below are missing:

- a Chrome or Edge binary in the test environment (there is none; Playwright
  runs Chromium for the web app, not an extension host), and
- a real iSAMS/PowerSchool/Gibbon tenant that refuses framing, and
- a store listing or an enterprise policy that distributes the extension.

No store publication, no host source change and no real host credential is part
of this day. Until those inputs exist, do not claim the extension runtime as
proven.
