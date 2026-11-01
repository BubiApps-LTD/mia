// SPDX-License-Identifier: AGPL-3.0-only

import { Navigate } from "@tanstack/react-router";
import type { ReactNode } from "react";

import { ActionsPage } from "@/actions/actions-page";
import { ProposalPage } from "@/actions/proposal-page";
import { useAuthStatus } from "@/api/queries";
import { ConnectionPage } from "@/connections/connection-page";
import { ConnectionsList } from "@/connections/connections-list";
import { DataPage } from "@/data/data-page";
import { McpPage } from "@/mcp/mcp-page";
import { OAuthCallbackPage } from "@/oauth/oauth-callback";
import { SettingsPage } from "@/settings/settings-page";
import { UnassignedPage } from "@/unassigned/unassigned-page";

function SignedIn({ children }: { children: ReactNode }) {
  const auth = useAuthStatus();
  if (auth.data?.setup_required) return <Navigate to="/setup" />;
  if (auth.data !== undefined && !auth.data.authenticated) return <Navigate to="/login" />;
  if (auth.data === undefined) return null;
  return children;
}

export function ConnectionsRoute() {
  return (
    <SignedIn>
      <ConnectionsList />
    </SignedIn>
  );
}

export function ConnectionRoute({ connectionId }: { connectionId: string }) {
  return (
    <SignedIn>
      <ConnectionPage connectionId={connectionId} />
    </SignedIn>
  );
}

export function UnassignedRoute() {
  return (
    <SignedIn>
      <UnassignedPage />
    </SignedIn>
  );
}

export function DataRoute() {
  return (
    <SignedIn>
      <DataPage />
    </SignedIn>
  );
}

export function SettingsRoute() {
  return (
    <SignedIn>
      <SettingsPage />
    </SignedIn>
  );
}

export function McpRoute() {
  return (
    <SignedIn>
      <McpPage />
    </SignedIn>
  );
}

export function OAuthCallbackRoute() {
  return (
    <SignedIn>
      <OAuthCallbackPage />
    </SignedIn>
  );
}

export function ActionsRoute() {
  return (
    <SignedIn>
      <ActionsPage />
    </SignedIn>
  );
}

export function ProposalRoute({ proposalId }: { proposalId: string }) {
  return (
    <SignedIn>
      <ProposalPage proposalId={proposalId} />
    </SignedIn>
  );
}
