// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";

import { useAuthStatus } from "@/api/queries";
import { ProjectPage } from "@/projects/project-page";

export function ProjectRoute({ projectId }: { projectId: string }) {
  const auth = useAuthStatus();
  if (auth.data?.setup_required) return <Navigate to="/setup" />;
  if (auth.data !== undefined && !auth.data.authenticated) return <Navigate to="/login" />;
  if (auth.data === undefined) return null;
  return <ProjectPage projectId={projectId} />;
}
