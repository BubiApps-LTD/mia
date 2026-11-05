// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";

import { useSetupState } from "@/api/queries";
import { ErrorState, LoadingState } from "@/components/states";
import { ProjectsList } from "@/projects/projects-list";

/** The Projects page; an unfinished setup sends the owner back to the wizard. */
export function HomePage() {
  const setup = useSetupState(true);
  if (setup.data !== undefined && !setup.data.completed) return <Navigate to="/setup" />;
  if (setup.data?.completed) return <ProjectsList />;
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
