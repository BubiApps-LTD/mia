// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { InboxIcon, PlugIcon } from "lucide-react";

import { DemoSandboxNote } from "@/actions/demo-sandbox-note";
import type { ConnectionSummary } from "@/api/client";
import { useConnections, useProjects, useSettings, useUnassigned } from "@/api/queries";
import { PublishBanner } from "@/components/publish-banner";
import { EmptyState, QueryState } from "@/components/states";
import { StatusHeader } from "@/components/status-header";
import { Badge } from "@/components/ui/badge";
import { OpenRequests } from "@/connections/open-requests";
import { HealthBadge, KindBadge, SyncLine } from "@/connections/parts";
import {
  BUILTIN_PREFIX,
  builtinOffText,
  connectionHealth,
  connectionProjects,
  noSyncReason,
  unassignedCount,
} from "@/connections/state";
import { unassignedText } from "@/projects/overview-state";
import { ProviderMark } from "@/sources/provider-mark";
import { isProviderId } from "@/sources/shared";
import { groupByState } from "@/connections/groups";
import { FRESHNESS_WORDS, summarizeFreshness } from "@/shell/freshness";
import { SourceCatalogDialog } from "@/sources/source-catalog";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";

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

function AssignedProjects({
  connection,
  projectNames,
}: {
  connection: ConnectionSummary;
  projectNames: ReadonlyMap<string, string>;
}) {
  const projects = connectionProjects(connection, projectNames);
  if (projects.length === 0) {
    return <span className="text-muted-foreground">Not assigned</span>;
  }
  return (
    <ul className="flex flex-wrap gap-1" aria-label={`Projects of ${connection.display_name}`}>
      {projects.map((p) => (
        <li key={p.project_id}>
          <Badge variant="secondary">{p.name}</Badge>
        </li>
      ))}
    </ul>
  );
}

/**
 * The Connections page (P13.10): every saved connection with its provider mark, kind (Shared or
 * Project-only), status as icon + words, its sync line (P13.18: waiting with the next run, queued,
 * running, or the newest day of data) and the projects it is assigned to. The credential
 * itself is never shown (U-08). An empty list offers "Connect a source"; items without a project are
 * announced with a link to "Needs project assignment".
 */
export function ConnectionsList() {
  const connections = useConnections();
  const projects = useProjects();
  // P24.85: a built-in source with no next run says why from its Outbound calls row, as the ECB tile does
  const settings = useSettings();
  const offReasons = new Map(
    (settings.data?.outbound ?? []).map((row) => [row.source, row.off_reason ?? null]),
  );
  const projectNames = new Map((projects.data ?? []).map((p) => [p.project_id, p.name]));
  const unassigned = useUnassigned();
  const waiting = unassignedCount(unassigned.data);
  const empty = connections.data !== undefined && connections.data.length === 0;
  const freshness =
    connections.data === undefined
      ? null
      : summarizeFreshness(connections.data.map((c) => connectionHealth(c).kind));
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
      {freshness?.state == null ? null : (
        <StatusHeader
          tone={freshness.state}
          word={FRESHNESS_WORDS[freshness.state]}
          cause={freshness.label}
        />
      )}
      <PublishBanner warehouse={connections.data?.[0]?.warehouse} />
      {waiting === 0 ? null : (
        <div
          className="flex flex-wrap items-center gap-3 rounded-md border border-warning/40 bg-warning-soft p-3 text-sm"
          role="region"
          aria-label="Needs project assignment"
        >
          <InboxIcon aria-hidden="true" className="size-4 text-warning" />
          <span>
            {/* the words Projects uses too (P13.32) */}
            {unassigned.data === undefined ? null : unassignedText(unassigned.data)}.
          </span>
          <Link to="/connections/unassigned" className="font-medium text-primary underline">
            Review
          </Link>
        </div>
      )}
      <QueryState query={connections} label="connections">
        {(list) =>
          list.length === 0 ? (
            <EmptyState
              icon={PlugIcon}
              title="No connections yet"
              ask="Ask your agent to connect your first source; it sends you a page for the key."
              steps={[
                <SourceCatalogDialog key="catalog" projectId={null} />,
                <Link key="agent" to="/agents" className="font-medium text-primary underline">
                  Connect your agent first
                </Link>,
              ]}
            >
              Connect a source to start pulling its data. A shared account is connected once and
              then assigned to your projects.
            </EmptyState>
          ) : (
            <Table className="w-full text-left text-sm">
              <TableCaption className="sr-only">Saved connections</TableCaption>
              <TableHeader>
                <TableRow className="border-b-2 border-border">
                  <TableHead scope="col" className="py-2 whitespace-normal">
                    Connection
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Kind
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Status
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Sync
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Projects
                  </TableHead>
                </TableRow>
              </TableHeader>
              {groupByState(list).map(({ bucket, connections: group }) => (
                <TableBody
                  key={bucket}
                  aria-label={`${FRESHNESS_WORDS[bucket]} (${String(group.length)})`}
                >
                  <TableRow className="border-b border-border">
                    <TableHead
                      scope="rowgroup"
                      colSpan={5}
                      className="pt-4 pb-1 text-xs font-semibold tracking-wide whitespace-normal text-muted-foreground uppercase"
                    >
                      {FRESHNESS_WORDS[bucket]} · {String(group.length)}
                    </TableHead>
                  </TableRow>
                  {group.map((c) => (
                    <TableRow key={c.connection_id} className="border-b border-border">
                      <TableCell className="py-2 pr-3 whitespace-normal">
                        <span className="flex items-center gap-3">
                          <ConnectionMark connection={c} />
                          <span className="min-w-0">
                            <Link
                              to="/connections/$connectionId"
                              params={{ connectionId: c.connection_id }}
                              className="font-medium underline-offset-4 hover:underline"
                            >
                              {c.display_name}
                            </Link>
                            {/* P24.55: a demo ad connection's changes run on the demo sandbox */}
                            {c.writes_available && c.demo ? (
                              <DemoSandboxNote source={c.source} />
                            ) : null}
                          </span>
                        </span>
                      </TableCell>
                      <TableCell className="pr-3 whitespace-normal">
                        <KindBadge level={c.level} />
                      </TableCell>
                      <TableCell className="pr-3 whitespace-normal">
                        <HealthBadge connection={c} />
                      </TableCell>
                      <TableCell className="pr-3 whitespace-normal">
                        {c.connection_id.startsWith(BUILTIN_PREFIX) &&
                        builtinOffText(offReasons.get(c.source)) !== null ? (
                          // P24.85: an off built-in source says why, never "Waiting for first sync"
                          <span className="text-sm">
                            {builtinOffText(offReasons.get(c.source))}
                          </span>
                        ) : (
                          <SyncLine
                            connection={c}
                            className="text-sm"
                            fallback={noSyncReason(c) ?? "Not syncing"}
                          />
                        )}
                      </TableCell>
                      <TableCell className="whitespace-normal">
                        <AssignedProjects connection={c} projectNames={projectNames} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              ))}
            </Table>
          )
        }
      </QueryState>
      <OpenRequests />
    </section>
  );
}
