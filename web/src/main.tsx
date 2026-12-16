import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { branding } from "./lib/branding";
import { restoreTheme } from "./lib/theme";
import "./styles.css";
// Stillwater — the final frontend overhaul. Imported last so it wins over the
// legacy sheet without editing it.
import "./styles/stillwater.css";

// The host brand colour no longer recolours --accent: the Stillwater palette
// owns the accent. (Previously VITE_BRAND_PRIMARY forced a hot-pink accent
// over the whole site at startup.)
restoreTheme();
document.documentElement.lang = branding.defaultLocale;
document.documentElement.dir = branding.defaultLocale === "ar" ? "rtl" : "ltr";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
