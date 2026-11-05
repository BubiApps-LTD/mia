// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";

import { useSetupState } from "@/api/queries";
import { ErrorState, LoadingState } from "@/components/states";
import { ProjectsList } from "@/projects/projects-list";
import { finishLaterStep } from "@/setup/finish-later";

/**
 * The Projects page; an unfinished setup sends the owner back to the wizard, unless they left it with
 * "Finish later" in this browser session (P11.18): then Projects opens with "Continue setup".
 */
export function HomePage() {
  const setup = useSetupState(true);
  if (setup.data !== undefined) {
    if (setup.data.completed || finishLaterStep() !== null) return <ProjectsList />;
    return <Navigate to="/setup" />;
  }
  if (setup.isError) {
    return (
      <ErrorState
        title="Couldn't load the panel"
        message={setup.error.message}
        onRetry={() => {
          void setup.refetch();
        }}
      />
    );
  }
  return <LoadingState label="the panel" shape="cards" />;
}
