// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";

import type { AppInfo } from "@/api/client";
import { cn } from "@/lib/utils";
import { AppMonogram } from "@/projects/overview-parts";
import { appIconPath } from "@/projects/overview-state";

/**
 * An app's icon (P13.09, ADR-0035): the monogram, replaced by the stored icon once
 * `GET /api/projects/{id}/apps/{app_id}/icon` returns one. Until a connector supplies icons the endpoint
 * answers 404 and the monogram stays. Decorative: the app's name is always written next to it.
 */
export function AppIcon({
  projectId,
  app,
  size = "md",
}: {
  projectId: string;
  app: AppInfo;
  size?: "sm" | "md";
}) {
  const [state, setState] = useState<"loading" | "loaded" | "missing">("loading");
  return (
    <span className="inline-flex shrink-0" data-app-icon-state={state}>
      {state === "loaded" ? null : <AppMonogram app={app} size={size} />}
      {state === "missing" ? null : (
        <img
          src={appIconPath(projectId, app.app_id)}
          alt=""
          aria-hidden="true"
          data-app-icon=""
          className={
            state === "loaded"
              ? cn("rounded-lg border border-border", size === "sm" ? "size-8" : "size-10")
              : "hidden"
          }
          onLoad={() => {
            setState("loaded");
          }}
          onError={() => {
            setState("missing");
          }}
        />
      )}
    </span>
  );
}
