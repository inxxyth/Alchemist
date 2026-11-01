import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { branding } from "./lib/branding";
import "./styles.css";

if (branding.brandColor) {
  document.documentElement.style.setProperty("--accent", branding.brandColor);
}
document.documentElement.lang = branding.defaultLocale;
document.documentElement.dir = branding.defaultLocale === "ar" ? "rtl" : "ltr";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
