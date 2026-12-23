// SPDX-License-Identifier: AGPL-3.0-only

// Light/dark theme (P2.10). The owner picks system, light or dark; the choice stays in this browser
// only (localStorage) and "system" follows `prefers-color-scheme`. The resolved theme is written to
// `<html data-theme>`, which selects the token block in index.css; components read tokens only.

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

export type ThemePreference = "system" | "light" | "dark";
export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "mia.theme";
export const THEME_PREFERENCES: readonly ThemePreference[] = ["system", "light", "dark"];
export const THEME_LABELS: Record<ThemePreference, string> = {
  system: "System",
  light: "Light",
  dark: "Dark",
};
const DARK_QUERY = "(prefers-color-scheme: dark)";

function isPreference(value: unknown): value is ThemePreference {
  return typeof value === "string" && (THEME_PREFERENCES as readonly string[]).includes(value);
}

export function readPreference(): ThemePreference {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    return isPreference(stored) ? stored : "system";
  } catch {
    return "system";
  }
}

function systemTheme(): Theme {
  return typeof window.matchMedia === "function" && window.matchMedia(DARK_QUERY).matches
    ? "dark"
    : "light";
}

export function resolveTheme(preference: ThemePreference): Theme {
  return preference === "system" ? systemTheme() : preference;
}

/** Write the resolved theme to the root element (before the first render and on every change). */
export function applyTheme(preference: ThemePreference = readPreference()): Theme {
  const theme = resolveTheme(preference);
  document.documentElement.dataset["theme"] = theme;
  return theme;
}

/**
 * Keep `<html data-theme>` in step with the stored choice and the OS setting on every page, whatever is
 * mounted (P24.37: below 1024 px the account menu lives in a closed drawer). Called once from main.tsx
 * after applyTheme(); it applies readPreference() on an OS scheme change and on a choice stored in
 * another tab. Returns the function that stops following (tests).
 */
export function followSystemTheme(): () => void {
  const follow = () => {
    applyTheme(readPreference());
  };
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === THEME_STORAGE_KEY) follow();
  };
  const query = typeof window.matchMedia === "function" ? window.matchMedia(DARK_QUERY) : null;
  query?.addEventListener("change", follow);
  window.addEventListener("storage", onStorage);
  return () => {
    query?.removeEventListener("change", follow);
    window.removeEventListener("storage", onStorage);
  };
}

export function useThemePreference(): [ThemePreference, (next: ThemePreference) => void] {
  const [preference, setPreference] = useState<ThemePreference>(readPreference);

  useEffect(() => {
    applyTheme(preference);
  }, [preference]);

  const choose = useCallback((next: ThemePreference) => {
    try {
      if (next === "system") window.localStorage.removeItem(THEME_STORAGE_KEY);
      else window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // storage can be unavailable (private mode); the choice then lasts for this page only
    }
    setPreference(next);
  }, []);

  return [preference, choose];
}

function subscribeToRootTheme(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => {
    observer.disconnect();
  };
}

function rootTheme(): Theme {
  return document.documentElement.dataset["theme"] === "dark" ? "dark" : "light";
}

/** The theme the page shows now (`<html data-theme>`), for widgets that pick their own palette
 * (the toaster). It follows every change, whoever made it; P13.02 replaces `next-themes` with it. */
export function useResolvedTheme(): Theme {
  return useSyncExternalStore(subscribeToRootTheme, rootTheme, () => "light");
}
