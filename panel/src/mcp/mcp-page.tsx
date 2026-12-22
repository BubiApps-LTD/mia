// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import type { McpIssuedToken, McpTab, McpTokenInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { MCP_QUERY_KEY, useMcpCalls, useMcpTab } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { ErrorText } from "@/components/form";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ConnectTab } from "@/mcp/connect-tab";
import { OAuthClientsSection } from "@/mcp/oauth-section";
import { PERMISSION_NAMES, tableAccessText } from "@/mcp/clients";
import { SELECT_CLASS } from "@/projects/shared";
import { LocalTime } from "@/components/local-time";

type Project = McpTab["projects"][number];

function projectsText(token: McpTokenInfo, projects: Project[]): string {
  if (token.projects === null) return "All projects";
  return token.projects
    .map((id) => projects.find((p) => p.project_id === id)?.name ?? id)
    .join(", ");
}

function TokenRow({ token, projects }: { token: McpTokenInfo; projects: Project[] }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function revoke() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/mcp/tokens/{token_id}/revoke", {
      params: { path: { token_id: token.token_id } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The token could not be revoked."));
      return;
    }
    queryClient.setQueryData(MCP_QUERY_KEY, data);
  }

  return (
    <li className="space-y-2 rounded-md border border-border p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium">{token.name}</p>
          <p className="text-sm text-muted-foreground">
            {token.token_id} · created <LocalTime value={token.created_at} />
          </p>
        </div>
        {token.active ? (
          // P20.04 (X-24): revoking cannot be undone, so it asks first
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                aria-label={`Revoke ${token.name}`}
              >
                Revoke
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>{`Revoke ${token.name}?`}</AlertDialogTitle>
                <AlertDialogDescription>
                  {token.kind === "grant"
                    ? "The local agent loses access at its next call, and agent-header stops making tokens for it."
                    : "The agent using it loses access at its next call."}
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={() => void revoke()}>
                  {token.kind === "grant" ? "Revoke access" : "Revoke token"}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        ) : null}
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="font-medium">Status</dt>
        <dd>
          {token.revoked_at !== null ? (
            <>
              Revoked <LocalTime value={token.revoked_at} />
            </>
          ) : token.active ? (
            "Active"
          ) : token.expires_at ? (
            <>
              Expired <LocalTime value={token.expires_at} />
            </>
          ) : (
            "Inactive"
          )}
        </dd>
        {token.expires_at && token.active ? (
          <>
            <dt className="font-medium">Expires</dt>
            <dd>
              <LocalTime value={token.expires_at} />
            </dd>
          </>
        ) : null}
        <dt className="font-medium">Permissions</dt>
        <dd>{token.scopes.map((s) => PERMISSION_NAMES[s]).join(", ")}</dd>
        <dt className="font-medium">Projects</dt>
        <dd>{projectsText(token, projects)}</dd>
        <dt className="font-medium">Tables</dt>
        <dd>{tableAccessText(token.tables, token.user_level_tables)}</dd>
      </dl>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

/** The recent MCP tool calls; arguments and errors are what the agent sent and saw (plain text, S-08). */
export function RecentCalls({ tokens }: { tokens: McpTokenInfo[] }) {
  const id = useId();
  const [tokenId, setTokenId] = useState("");
  // V-38: the list refreshes itself while the tab is open; "Updated …" says how fresh it is
  const calls = useMcpCalls(tokenId, 15_000);
  return (
    <section className="space-y-3" aria-labelledby={`${id}-calls`}>
      <h2 id={`${id}-calls`} className="text-lg font-semibold">
        Recent calls
      </h2>
      <p className="text-sm text-muted-foreground">
        What your agents asked MIA, newest first. Arguments are shown as the agent sent them.
      </p>
      <div className="flex flex-wrap items-end gap-2">
        <div className="space-y-1">
          <label htmlFor={`${id}-token`} className="block text-sm font-medium">
            Token
          </label>
          <select
            id={`${id}-token`}
            className={SELECT_CLASS}
            value={tokenId}
            onChange={(e) => {
              setTokenId(e.target.value);
            }}
          >
            <option value="">All tokens</option>
            {tokens.map((t) => (
              <option key={t.token_id} value={t.token_id}>
                {t.name}
              </option>
            ))}
          </select>
        </div>
        <Button variant="outline" onClick={() => void calls.refetch()}>
          Refresh
        </Button>
        {calls.dataUpdatedAt === 0 ? null : (
          <p className="self-center text-sm text-muted-foreground">
            Updated{" "}
            {new Date(calls.dataUpdatedAt).toLocaleTimeString(undefined, {
              hour: "numeric",
              minute: "2-digit",
            })}
          </p>
        )}
      </div>
      <QueryFallback query={calls} label="recent calls" />
      {calls.data === undefined ? null : calls.data.calls.length === 0 ? (
        <p className="text-muted-foreground">
          No requests yet. Ask your agent a question and it shows up here.
        </p>
      ) : (
        <div tabIndex={0} role="region" aria-label="Recent calls table" className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border">
                <th scope="col" className="p-2">
                  Time
                </th>
                <th scope="col" className="p-2">
                  Token
                </th>
                <th scope="col" className="p-2">
                  Tool
                </th>
                <th scope="col" className="p-2">
                  Arguments
                </th>
                <th scope="col" className="p-2">
                  Duration
                </th>
                <th scope="col" className="p-2">
                  Rows
                </th>
                <th scope="col" className="p-2">
                  Error
                </th>
              </tr>
            </thead>
            <tbody>
              {calls.data.calls.map((call) => (
                <tr key={call.call_id} className="border-b border-border align-top">
                  <td className="p-2 whitespace-nowrap">
                    <LocalTime value={call.called_at} />
                  </td>
                  <td className="p-2">{call.token_name ?? call.token_id ?? "none"}</td>
                  <td className="p-2">
                    <code>{call.tool}</code>
                  </td>
                  <td className="p-2">
                    <code className="text-xs break-all whitespace-pre-wrap">{call.arguments}</code>
                  </td>
                  <td className="p-2 whitespace-nowrap">{call.duration_ms} ms</td>
                  <td className="p-2">{call.row_count ?? ""}</td>
                  <td className="p-2">{call.error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

type Section = "connect" | "tokens" | "calls";

/**
 * The Agents page (P13.11): tabs Connect a client (token, client steps, first call, try asking),
 * Access tokens (list, revoke, OAuth clients) and Recent calls. Path `/agents`; `/mcp` is the endpoint.
 */
export function McpPage() {
  const tab = useMcpTab();
  const queryClient = useQueryClient();
  const [issued, setIssued] = useState<McpIssuedToken | null>(null);
  const [section, setSection] = useState<Section>("connect");
  const data = tab.data;
  const ownTokens = data?.tokens.filter((t) => t.kind === "token") ?? [];
  const grants = data?.tokens.filter((t) => t.kind === "grant") ?? [];
  const helperTokens = data?.tokens.filter((t) => t.kind === "helper") ?? [];
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold">Agents</h1>
      <p className="text-muted-foreground">
        Give each agent its own access token. Limit what it can see, and revoke it any time.
      </p>
      <QueryFallback query={tab} label="the agent settings" shape="detail" />
      {data === undefined ? null : (
        <Tabs
          value={section}
          onValueChange={(value) => {
            setSection(value as Section);
          }}
        >
          <TabsList variant="line" aria-label="Agents sections">
            <TabsTrigger value="connect">Connect your agent</TabsTrigger>
            <TabsTrigger value="tokens">Access tokens</TabsTrigger>
            <TabsTrigger value="calls">Recent calls</TabsTrigger>
          </TabsList>
          <TabsContent value="connect" className="pt-4">
            <ConnectTab
              tab={data}
              issued={issued}
              onIssued={(created) => {
                setIssued(created);
                if (created !== null)
                  void queryClient.invalidateQueries({ queryKey: MCP_QUERY_KEY });
              }}
            />
          </TabsContent>
          <TabsContent value="tokens" className="space-y-6 pt-4">
            <section className="space-y-3" aria-labelledby="mcp-tokens">
              <h2 id="mcp-tokens" className="text-lg font-semibold">
                Tokens ({ownTokens.length})
              </h2>
              {ownTokens.length === 0 ? (
                <p className="text-muted-foreground">
                  {helperTokens.length === 0
                    ? "No token yet; MIA refuses every agent request. Create one under Connect your agent."
                    : "No token made here yet; only the header helper tokens below reach MIA."}
                </p>
              ) : (
                <ul className="space-y-2" aria-label="Tokens">
                  {ownTokens.map((token) => (
                    <TokenRow key={token.token_id} token={token} projects={data.projects} />
                  ))}
                </ul>
              )}
            </section>
            {grants.length === 0 ? null : (
              // P21.08: the local agent grant the human gave on the admin setup page ("Allow this agent")
              <section className="space-y-3" aria-labelledby="mcp-agent-grant">
                <h2 id="mcp-agent-grant" className="text-lg font-semibold">
                  Local agent
                </h2>
                <p className="text-sm text-muted-foreground">
                  What you allowed the agent that runs agent-header on this machine. Its tokens
                  never get more than this; revoking it stops them all.
                </p>
                <ul className="space-y-2" aria-label="Local agent access">
                  {grants.map((grant) => (
                    <TokenRow key={grant.token_id} token={grant} projects={data.projects} />
                  ))}
                </ul>
              </section>
            )}
            {helperTokens.length === 0 ? null : (
              // P21.03: tokens minted by `docker exec mia agent-header` for a local agent's header helper
              <section className="space-y-3" aria-labelledby="mcp-helper-tokens">
                <h2 id="mcp-helper-tokens" className="text-lg font-semibold">
                  Header helper tokens ({helperTokens.length})
                </h2>
                <p className="text-sm text-muted-foreground">
                  Each run of agent-header makes one; it expires after 12 hours, and the agent runs
                  the helper again.
                </p>
                <ul className="space-y-2" aria-label="Header helper tokens">
                  {helperTokens.map((token) => (
                    <TokenRow key={token.token_id} token={token} projects={data.projects} />
                  ))}
                </ul>
              </section>
            )}
            <OAuthClientsSection />
          </TabsContent>
          <TabsContent value="calls" className="pt-4">
            <RecentCalls tokens={data.tokens} />
          </TabsContent>
        </Tabs>
      )}
    </section>
  );
}
