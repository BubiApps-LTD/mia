// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { InboxIcon, PlugIcon } from "lucide-react";

import type { ConnectionSummary } from "@/api/client";
import { useConnections, useUnassigned } from "@/api/queries";
import { ErrorText } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { HealthBadge, KindBadge } from "@/connections/parts";
import { formatUtc } from "@/connections/shared";
import { lastSyncText, unassignedCount } from "@/connections/state";
import { ProviderMark } from "@/sources/provider-mark";
import { isProviderId } from "@/sources/shared";
import { SourceCatalogDialog } from "@/sources/source-catalog";

function ConnectionMark({ connection }: { connection: ConnectionSummary }) {
  return isProviderId(connection.source) ? (
    <ProviderMark provider={connection.source} />
  ) : (
    <span
      aria-hidden="true"
      className="inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-muted text-sm font-semibold text-muted-foreground"
    >
      {connection.source.slice(0, 2).toUpperCase()}
    </span>
  );
}

function AssignedProjects({ connection }: { connection: ConnectionSummary }) {
  if (connection.projects.length === 0) {
    return <span className="text-muted-foreground">Not assigned</span>;
  }
  return (
    <ul className="flex flex-wrap gap-1" aria-label={`Projects of ${connection.display_name}`}>
      {connection.projects.map((p) => (
        <li key={p.project_id}>
          <Badge variant="secondary">{p.name}</Badge>
        </li>
      ))}
    </ul>
  );
}

/**
 * The Connections page (P13.10): every saved connection with its provider mark, kind (Shared or
 * Project-only), status as icon + words, last sync and the projects it is assigned to. The credential
 * itself is never shown (U-08). An empty list offers "Connect a source"; items without a project are
 * announced with a link to "Needs project assignment".
 */
export function ConnectionsList() {
  const connections = useConnections();
  const unassigned = useUnassigned();
  const waiting = unassignedCount(unassigned.data);
  const empty = connections.data !== undefined && connections.data.length === 0;
  return (
    <section className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Connections</h1>
        {empty ? null : <SourceCatalogDialog projectId={null} />}
      </div>
      <p className="text-muted-foreground">
        Every account you&apos;ve connected. Shared accounts (like a Google Ads manager account) are
        connected once and assigned to any project.
      </p>
      {waiting === 0 ? null : (
        <div
          className="flex flex-wrap items-center gap-3 rounded-md border-2 border-warning/40 bg-warning-soft p-3 text-sm"
          role="region"
          aria-label="Needs project assignment"
        >
          <InboxIcon aria-hidden="true" className="size-4 text-warning" />
          <span>
            {waiting} {waiting === 1 ? "item isn't" : "items aren't"} in a project yet.
          </span>
          <Link to="/connections/unassigned" className="font-medium text-primary underline">
            Review
          </Link>
        </div>
      )}
      {connections.isError ? <ErrorText>{connections.error.message}</ErrorText> : null}
      {connections.data === undefined ? null : empty ? (
        <Empty className="border-2 border-dashed border-border">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <PlugIcon aria-hidden="true" />
            </EmptyMedia>
            <EmptyTitle>No connections yet</EmptyTitle>
            <EmptyDescription>
              Connect a source to start pulling its data. A shared account is connected once and
              then assigned to your projects.
            </EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <SourceCatalogDialog projectId={null} />
          </EmptyContent>
        </Empty>
      ) : (
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Saved connections</caption>
          <thead>
            <tr className="border-b-2 border-border">
              <th scope="col" className="py-2">
                Connection
              </th>
              <th scope="col">Kind</th>
              <th scope="col">Status</th>
              <th scope="col">Last sync</th>
              <th scope="col">Projects</th>
            </tr>
          </thead>
          <tbody>
            {connections.data.map((c) => (
              <tr key={c.connection_id} className="border-b border-border">
                <td className="py-2 pr-3">
                  <span className="flex items-center gap-3">
                    <ConnectionMark connection={c} />
                    <Link
                      to="/connections/$connectionId"
                      params={{ connectionId: c.connection_id }}
                      className="font-medium underline-offset-4 hover:underline"
                    >
                      {c.display_name}
                    </Link>
                  </span>
                </td>
                <td className="pr-3">
                  <KindBadge level={c.level} />
                </td>
                <td className="pr-3">
                  <HealthBadge connection={c} />
                </td>
                <td className="pr-3">
                  <span {...(c.last_sync_at === null ? {} : { title: formatUtc(c.last_sync_at) })}>
                    {lastSyncText(c.last_sync_at)}
                  </span>
                </td>
                <td>
                  <AssignedProjects connection={c} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
