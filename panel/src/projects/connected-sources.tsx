// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { EllipsisIcon, LogInIcon } from "lucide-react";
import { useState } from "react";

import type { BindingCreate, ConnectionSummary, ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  CONNECTIONS_QUERY_KEY,
  SOURCES_QUERY_KEY,
  useConnections,
  useSourceCards,
} from "@/api/queries";
import { ErrorText } from "@/components/form";
import { QueryFallback } from "@/components/states";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { HealthBadge, KindBadge, SyncLine, SyncNowButton } from "@/connections/parts";
import { useSignIn } from "@/connections/sign-in";
import { signInProvider } from "@/connections/state";
import { projectConnections } from "@/projects/overview-state";
import { assignedParts, partsSummary, useProjectUpdate } from "@/projects/shared";
import { ProviderDialog } from "@/sources/provider-dialog";
import { ProviderMark } from "@/sources/provider-mark";
import { isProviderId } from "@/sources/shared";

/**
 * "Connected to this project" (P13.20, V-04/V-05): one row per connection the project owns or has a part
 * bound from, with its mark, name, Shared/Project-only badge, readiness, sync line and what is assigned
 * in plain words. A row's menu holds Manage (the provider dialog, where "Advanced: assign by ID" lives)
 * and, for a shared connection, "Remove from project…" behind a confirm. No slug, raw selector type or
 * assignment method is shown. Setup and sync state only (U-01).
 */
export function ConnectedSources({ detail }: { detail: ProjectDetail }) {
  const projectId = detail.project.project_id;
  const connections = useConnections();
  const cards = useSourceCards(projectId);
  const [managing, setManaging] = useState<ConnectionSummary | null>(null);
  const [removing, setRemoving] = useState<ConnectionSummary | null>(null);
  const remove = useRemoveFromProject(detail);

  if (connections.data === undefined) {
    return <QueryFallback query={connections} label="the connected sources" />;
  }
  const listed = projectConnections(projectId, connections.data).sort((a, b) =>
    a.display_name.localeCompare(b.display_name),
  );
  const card =
    managing === null ? undefined : cards.data?.find((c) => c.source === managing.source);
  return (
    <section className="space-y-3" aria-labelledby="connected-sources">
      <h2 id="connected-sources" className="text-lg font-semibold">
        Connected to this project
      </h2>
      {listed.length === 0 ? (
        <p className="text-muted-foreground">
          Nothing is connected to {detail.project.name} yet. Pick a source below.
        </p>
      ) : (
        <ul className="space-y-2" aria-label="Connected to this project">
          {listed.map((c) => (
            <li key={c.connection_id}>
              <SourceRow
                connection={c}
                bindings={detail.bindings.filter((b) => b.connection_id === c.connection_id)}
                onManage={() => {
                  setManaging(c);
                }}
                onRemove={() => {
                  setRemoving(c);
                }}
              />
            </li>
          ))}
        </ul>
      )}
      {remove.error === null ? null : <ErrorText>{remove.error}</ErrorText>}
      {managing === null || card === undefined ? null : (
        <ProviderDialog
          key={managing.connection_id}
          card={card}
          projectId={projectId}
          initialConnectionId={managing.connection_id}
          onClose={() => {
            setManaging(null);
          }}
        />
      )}
      <AlertDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) setRemoving(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Remove {removing?.display_name} from {detail.project.name}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              MIA stops pulling its data into this project. Data already synced stays.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (removing !== null) void remove.run(removing.connection_id);
              }}
            >
              Remove from project
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

function SourceRow({
  connection: c,
  bindings,
  onManage,
  onRemove,
}: {
  connection: ConnectionSummary;
  bindings: ProjectDetail["bindings"];
  onManage: () => void;
  onRemove: () => void;
}) {
  const shared = c.level === "account";
  const parts = assignedParts(bindings);
  const summary = partsSummary(parts);
  return (
    <div
      className="flex items-start gap-3 rounded-lg border border-border p-3"
      data-connection={c.connection_id}
    >
      {isProviderId(c.source) ? <ProviderMark provider={c.source} /> : null}
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{c.display_name}</span>
          <KindBadge level={c.level} />
          <HealthBadge connection={c} />
        </div>
        <SyncLine connection={c} className="block text-sm text-muted-foreground" />
        {summary === null ? (
          <p className="text-sm" data-assigned="">
            {parts.length === 0
              ? "Everything this key reads belongs to this project."
              : parts.map((part, index) => (
                  <span key={`${part.words}/${part.id}`}>
                    {index === 0 ? null : " · "}
                    {part.words}{" "}
                    {part.name === null ? (
                      <span className="font-mono text-muted-foreground">{part.id}</span>
                    ) : (
                      <>
                        {part.name} <span className="text-muted-foreground">({part.id})</span>
                      </>
                    )}
                  </span>
                ))}
          </p>
        ) : (
          // P24.05 (X-06): many parts read as a count; their names and IDs wait in the disclosure
          <details className="text-sm" data-assigned="">
            <summary className="cursor-pointer">{summary} assigned</summary>
            <ul className="mt-1 space-y-0.5 pl-4">
              {parts.map((part) => (
                <li key={`${part.words}/${part.id}`}>
                  {part.words}{" "}
                  {part.name === null ? (
                    <span className="font-mono text-muted-foreground">{part.id}</span>
                  ) : (
                    <>
                      {part.name} <span className="text-muted-foreground">({part.id})</span>
                    </>
                  )}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
      {/* R-06: Sync now on each row, so a first sync never waits on a trip to the connection page;
          P24.58 (INDIE-03): a source that waits for its sign-in has the sign-in in that slot instead */}
      {c.needs_sign_in ? (
        <SignInButton connection={c} />
      ) : c.sync.can_sync_now || c.sync.activity !== "idle" ? (
        <SyncNowButton connection={c} size="sm" label={c.display_name} />
      ) : null}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" aria-label={`More for ${c.display_name}`}>
            <EllipsisIcon aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={onManage}>Manage</DropdownMenuItem>
          <DropdownMenuItem asChild>
            <Link to="/connections/$connectionId" params={{ connectionId: c.connection_id }}>
              Open connection
            </Link>
          </DropdownMenuItem>
          {shared && bindings.length > 0 ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={onRemove}>
                Remove from project…
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

/** The card's primary action while the source waits for its browser sign-in: nothing syncs before it. */
function SignInButton({ connection: c }: { connection: ConnectionSummary }) {
  const { error, start } = useSignIn(c.connection_id);
  return (
    <div className="flex flex-col items-end gap-1">
      <Button size="sm" onClick={() => void start()}>
        <LogInIcon aria-hidden="true" />
        Sign in with {signInProvider(c.source)}
      </Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

/** Removes every part of one connection from the project, then refreshes the project and the sources. */
function useRemoveFromProject(detail: ProjectDetail) {
  const client = useApi();
  const update = useProjectUpdate();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const projectId = detail.project.project_id;
  async function run(connectionId: string) {
    setError(null);
    for (const b of detail.bindings.filter((x) => x.connection_id === connectionId)) {
      const { data, error: failure } = await client.DELETE("/api/projects/{project_id}/bindings", {
        params: {
          path: { project_id: projectId },
          query: {
            connection_id: b.connection_id,
            selector_type: b.selector_type as BindingCreate["selector_type"],
            selector_value: b.selector_value,
          },
        },
      });
      if (data === undefined) {
        setError(errorMessage(failure, "Couldn't remove it from this project. Try again."));
        break;
      }
      update(data);
    }
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
    void queryClient.invalidateQueries({ queryKey: SOURCES_QUERY_KEY });
  }
  return { error, run };
}
