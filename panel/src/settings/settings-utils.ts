// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import type { SettingsState } from "@/api/client";
import { SETTINGS_QUERY_KEY } from "@/api/queries";

// The Settings sub-pages' helpers (P24.09 split settings-page.tsx into one file per section).

export type LogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL";
export const LOG_LEVELS: LogLevel[] = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];

export function formatBytes(size: number): string {
  if (size < 1024) return `${String(size)} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 * 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  return `${(size / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

/** Keeps the cached settings in step after a change. */
export function useSettingsUpdate() {
  const queryClient = useQueryClient();
  return (patch: Partial<SettingsState>) => {
    queryClient.setQueryData<SettingsState>(SETTINGS_QUERY_KEY, (current) =>
      current === undefined ? current : { ...current, ...patch },
    );
  };
}
