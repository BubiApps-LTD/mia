// SPDX-License-Identifier: AGPL-3.0-only

import { MoonIcon, SunIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useResolvedTheme, useThemePreference } from "@/theme/theme";

/**
 * The sun/moon theme switch of the pages outside the shell (P13.22, V-14): sign-in and the setup
 * wizard. It flips between light and dark from the theme on screen; until it is used, the theme
 * follows the system. The account menu inside the shell still offers System, Light and Dark.
 */
export function ThemeToggle() {
  const [, choose] = useThemePreference();
  const theme = useResolvedTheme();
  const next = theme === "dark" ? "light" : "dark";
  const Icon = theme === "dark" ? SunIcon : MoonIcon;
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      aria-label={`Switch to ${next} theme`}
      title={`Switch to ${next} theme`}
      onClick={() => {
        choose(next);
      }}
    >
      <Icon aria-hidden="true" />
    </Button>
  );
}
