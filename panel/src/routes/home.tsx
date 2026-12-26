// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";
import type { ReactNode } from "react";

import { useSetupState } from "@/api/queries";
import { ErrorState, LoadingState } from "@/components/states";
import { HomeConsole } from "@/home/home-page";
import { ProjectsList } from "@/projects/projects-list";
import { finishLaterStep } from "@/setup/finish-later";

/**
 * An unfinished setup sends the owner back to the wizard, unless they left it with "Finish later" in this
 * browser session (P11.18): then the page opens (Projects with "Continue setup").
 */
function SetupGate({ children }: { children: ReactNode }) {
  const setup = useSetupState(true);
  if (setup.data !== undefined) {
    if (setup.data.completed || finishLaterStep() !== null) return children;
    return <Navigate to="/setup" />;
  }
  if (setup.isError) {
    return (
      <ErrorState
        title="Couldn't load the panel"
        error={setup.error}
        failedAt={setup.errorUpdatedAt}
        onRetry={() => {
          void setup.refetch();
        }}
      />
    );
  }
  return <LoadingState label="the panel" shape="cards" />;
}

/** Home at `/` (P24.02, ADR-0060): needs you, freshness, agent activity, memory changes. */
export function HomePage() {
  return (
    <SetupGate>
      <HomeConsole />
    </SetupGate>
  );
}

/** The Projects list at `/projects` (it was `/` until P24.02). */
export function ProjectsPage() {
  return (
    <SetupGate>
      <ProjectsList />
    </SetupGate>
  );
}
