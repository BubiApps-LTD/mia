// SPDX-License-Identifier: AGPL-3.0-only

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "@/app";
import { createAppRouter } from "@/router";
import { applyTheme, followSystemTheme } from "@/theme/theme";
import "@/index.css";

const container = document.getElementById("root");
if (!container) throw new Error("#root element missing from index.html");

// Set the theme before the first paint so a dark-mode owner never sees a light flash, then follow the
// OS setting and other tabs on every page (P24.37).
applyTheme();
followSystemTheme();

createRoot(container).render(
  <StrictMode>
    <App router={createAppRouter()} />
  </StrictMode>,
);
