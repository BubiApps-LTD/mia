// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import type { McpIssuedToken, McpTab, McpTokenInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { MCP_QUERY_KEY, useMcpTab } from "@/api/queries";
import { EmptyState, QueryFallback } from "@/components/states";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AllowAgent } from "@/mcp/allow-agent";
import { ConnectTab } from "@/mcp/connect-tab";
import { OAuthClientsSection } from "@/mcp/oauth-section";
import type { Permission } from "@/mcp/requested";
import { type ClientId, liveGrant, PERMISSION_NAMES, tableAccessText } from "@/mcp/clients";
import { UtcTime } from "@/components/utc-time";
import { expiresSoonText, utcText } from "@/lib/time";

type Project = McpTab["projects"][number];

function projectsText(token: McpTokenInfo, projects: Project[]): string {
  if (token.projects === null) return "All projects";
  return token.projects
    .map((id) => projects.find((p) => p.project_id === id)?.name ?? id)
    .join(", ");
}

/** The revoke dialog's last-call sentence (P24.06, X-24): which token is safe to revoke. */
function lastCallSentence(at: string | null): string {
  return at === null ? "No calls yet." : `Last call ${utcText(at)}.`;
}

/** Who stops working when the token is revoked (P24.06). */
function stopsSentence(kind: McpTokenInfo["kind"]): string {
  return kind === "grant"
    ? "The local agent loses access at its next call, and agent-header stops making tokens for it."
    : "Every client set up with this token stops working at its next call.";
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
    <li
      className={`space-y-2 rounded-md border border-border p-3${token.active ? "" : "text-muted-foreground"}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium break-words">{token.name}</p>
          <p className="text-sm text-muted-foreground">
            {token.token_id} · created <UtcTime value={token.created_at} />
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
                  {`${stopsSentence(token.kind)} ${lastCallSentence(token.last_call_at ?? null)} This cannot be undone.`}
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
              Revoked <UtcTime value={token.revoked_at} />
            </>
          ) : token.active ? (
            "Active"
          ) : token.expires_at ? (
            <>
              Expired <UtcTime value={token.expires_at} />
            </>
          ) : (
            "Inactive"
          )}
        </dd>
        {token.active ? (
          <>
            <dt className="font-medium">Expires</dt>
            <dd>
              {token.expires_at ? (
                <>
                  <UtcTime value={token.expires_at} />
                  {expiresSoonText(token.expires_at)}
                </>
              ) : token.kind === "token" ? (
                // P24.60 (OPS-03): a token the owner made that never stops says so
                <span className="inline-flex flex-wrap items-center gap-2">
                  Never
                  <Badge variant="warning" data-never-expires>
                    Never expires
                  </Badge>
                </span>
              ) : (
                "Never"
              )}
            </dd>
          </>
        ) : null}
        <dt className="font-medium">Last call</dt>
        <dd>{token.last_call_at ? <UtcTime value={token.last_call_at} /> : "No calls yet"}</dd>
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

type Section = "connect" | "tokens";

/**
 * The Agents & access page (P13.11, P24.06, ADR-0060): tabs Connect your agent (client, token, client steps,
 * first call, hand-over prompt, try asking) and Access tokens (expiry, last call, revoke, OAuth clients). What
 * agents did is the Activity page. Path `/agents`; `/mcp` is the endpoint.
 */
export function McpPage({
  initialSection = "connect",
  requested,
}: {
  initialSection?: Section | undefined;
  /** P24.79: the permissions an agent asked for (`?permissions=`), preselected in the token form. */
  requested?: Permission[] | undefined;
}) {
  const tab = useMcpTab();
  const queryClient = useQueryClient();
  const [issued, setIssued] = useState<McpIssuedToken | null>(null);
  // P24.94: no client is preselected; the pick outlives a switch to Access tokens and back
  const [client, setClient] = useState<ClientId | null>(null);
  // P24.60: `/agents?section=tokens` (Home's expiring-token row, the palette) opens on Access tokens
  const [section, setSection] = useState<Section>(initialSection);
  const [asked, setAsked] = useState(initialSection);
  if (asked !== initialSection) {
    // a later link to another tab (the palette while this page is open) moves to it
    setAsked(initialSection);
    setSection(initialSection);
  }
  const [allowing, setAllowing] = useState(false);
  const data = tab.data;
  const ownTokens = data?.tokens.filter((t) => t.kind === "token") ?? [];
  const grants = data?.tokens.filter((t) => t.kind === "grant") ?? [];
  const helperTokens = data?.tokens.filter((t) => t.kind === "helper") ?? [];
  const liveHelperCount = helperTokens.filter((t) => t.active).length;
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold">Agents &amp; access</h1>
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
          </TabsList>
          <TabsContent value="connect" className="pt-4">
            <ConnectTab
              tab={data}
              issued={issued}
              handOver
              client={client}
              onClient={setClient}
              requested={requested}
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
                <EmptyState
                  compact
                  title={helperTokens.length === 0 ? "No token yet" : "No token made here yet"}
                  ask="Ask your agent to connect to MIA once you have set up its client."
                  steps={[
                    <Button
                      key="connect"
                      type="button"
                      variant="outline"
                      onClick={() => {
                        setSection("connect");
                      }}
                    >
                      Connect your agent
                    </Button>,
                  ]}
                >
                  {helperTokens.length === 0
                    ? "MIA refuses every agent request until a token exists."
                    : "Only the local agent's session tokens below reach MIA."}
                </EmptyState>
              ) : (
                <ul className="space-y-2" aria-label="Tokens">
                  {ownTokens.map((token) => (
                    <TokenRow key={token.token_id} token={token} projects={data.projects} />
                  ))}
                </ul>
              )}
            </section>
            {/* P21.08: the local agent grant the human gave on the admin setup page ("Allow this agent");
                P24.59 (OPS-16): always listed, so a missing grant reads as not allowed */}
            <section className="space-y-3" aria-labelledby="mcp-agent-grant">
              <h2 id="mcp-agent-grant" className="text-lg font-semibold">
                Local agent
              </h2>
              {liveGrant(data) === undefined ? (
                <>
                  <p className="text-sm">
                    Not allowed: docker exec mia agent-header makes no token for this machine&apos;s
                    agent.
                  </p>
                  {allowing ? (
                    <AllowAgent
                      onNext={() => {
                        setAllowing(false);
                      }}
                    />
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => {
                        setAllowing(true);
                      }}
                    >
                      Allow the agent on this machine
                    </Button>
                  )}
                </>
              ) : (
                <p className="text-sm text-muted-foreground">
                  Used by whoever runs docker exec mia agent-header on this host.
                </p>
              )}
              {grants.length === 0 ? null : (
                <ul className="space-y-2" aria-label="Local agent access">
                  {grants.map((grant) => (
                    <TokenRow key={grant.token_id} token={grant} projects={data.projects} />
                  ))}
                </ul>
              )}
              {/* P24.80: each run of agent-header mints one token; they are the local agent's sessions, so
                  the grant row above carries their newest call and the tokens fold away under it */}
              {helperTokens.length === 0 ? null : (
                <>
                  <p className="text-sm" data-testid="local-agent-sessions">
                    Sessions: {liveHelperCount} live
                  </p>
                  <details className="space-y-2">
                    <summary className="cursor-pointer text-sm">
                      Show the {helperTokens.length} session tokens
                    </summary>
                    <p className="text-sm text-muted-foreground">
                      Each run of agent-header makes one; it expires after 12 hours, and the agent
                      runs the helper again.
                    </p>
                    <ul className="space-y-2" aria-label="Session tokens">
                      {helperTokens.map((token) => (
                        <TokenRow key={token.token_id} token={token} projects={data.projects} />
                      ))}
                    </ul>
                  </details>
                </>
              )}
            </section>
            <OAuthClientsSection />
          </TabsContent>
        </Tabs>
      )}
    </section>
  );
}
