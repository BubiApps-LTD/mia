// SPDX-License-Identifier: AGPL-3.0-only

import { useId } from "react";

import { THEME_PREFERENCES, type ThemePreference, useThemePreference } from "@/theme/theme";

const LABELS: Record<ThemePreference, string> = {
  system: "System",
  light: "Light",
  dark: "Dark",
};

export function ThemeSelect() {
  const [preference, choose] = useThemePreference();
  const id = useId();
  return (
    <div className="flex items-center gap-2 text-sm">
      <label htmlFor={id} className="text-muted-foreground">
        Theme
      </label>
      <select
        id={id}
        value={preference}
        onChange={(e) => {
          choose(e.target.value as ThemePreference);
        }}
        className="h-8 rounded-md border border-input bg-background px-2 text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        {THEME_PREFERENCES.map((p) => (
          <option key={p} value={p}>
            {LABELS[p]}
          </option>
        ))}
      </select>
    </div>
  );
}
