// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useId, useState } from "react";

import type { McpIssuedToken, McpTab, McpTokenInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { MCP_QUERY_KEY, useMcpCalls, useMcpTab } from "@/api/queries";
import { ErrorText } from "@/components/form";
import { Button } from "@/components/ui/button";
import { formatUtc } from "@/connections/shared";
import { OAuthClientsSection } from "@/mcp/oauth-section";
import { IssuedToken, TokenCreateForm } from "@/mcp/token-flow";
import { SELECT_CLASS } from "@/projects/shared";

type Project = McpTab["projects"][number];

function projectsText(token: McpTokenInfo, projects: Project[]): string {
  if (token.projects === null) return "All projects";
  return token.projects
    .map((id) => projects.find((p) => p.project_id === id)?.name ?? id)
    .join(", ");
}

function tablesText(token: McpTokenInfo): string {
  const tables = token.tables === null ? "Every table" : token.tables.join(", ");
  return token.user_level_tables ? tables : `${tables}; user-level tables refused`;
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
            {token.token_id} · created {formatUtc(token.created_at)}
          </p>
        </div>
        {token.active ? (
          <Button
            variant="outline"
            size="sm"
            disabled={busy}
            aria-label={`Revoke ${token.name}`}
            onClick={() => void revoke()}
          >
            Revoke
          </Button>
        ) : null}
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="font-medium">Status</dt>
        <dd>{token.revoked_at === null ? "Active" : `Revoked ${formatUtc(token.revoked_at)}`}</dd>
        <dt className="font-medium">Scopes</dt>
        <dd>{token.scopes.join(", ")}</dd>
        <dt className="font-medium">Projects</dt>
        <dd>{projectsText(token, projects)}</dd>
        <dt className="font-medium">Tables</dt>
        <dd>{tablesText(token)}</dd>
      </dl>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

/** The recent MCP tool calls; arguments and errors are what the agent sent and saw (plain text, S-08). */
function RecentCalls({ tokens }: { tokens: McpTokenInfo[] }) {
  const id = useId();
  const [tokenId, setTokenId] = useState("");
  const calls = useMcpCalls(tokenId);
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
      </div>
      {calls.isError ? <ErrorText>{calls.error.message}</ErrorText> : null}
      {calls.data === undefined ? null : calls.data.calls.length === 0 ? (
        <p className="text-muted-foreground">No MCP call yet.</p>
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
                  <td className="p-2 whitespace-nowrap">{formatUtc(call.called_at)}</td>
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

/** The MCP tab: endpoint, tokens (create, list, revoke), OAuth clients and the recent calls. */
export function McpPage() {
  const tab = useMcpTab();
  const queryClient = useQueryClient();
  const [issued, setIssued] = useState<McpIssuedToken | null>(null);
  const data = tab.data;
  return (
    <section className="space-y-6">
      <nav aria-label="Breadcrumb" className="text-sm">
        <Link to="/" className="underline">
          All projects
        </Link>
      </nav>
      <h1 className="text-2xl font-semibold">MCP</h1>
      <p className="text-muted-foreground">
        Your AI agents reach MIA through one MCP server with a bearer token. Each token has its own
        scopes and projects; revoking it takes effect on the next request.
      </p>
      {tab.isError ? <ErrorText>{tab.error.message}</ErrorText> : null}
      {data === undefined ? null : (
        <>
          <section className="space-y-2" aria-labelledby="mcp-endpoint">
            <h2 id="mcp-endpoint" className="text-lg font-semibold">
              Endpoint
            </h2>
            <p>
              <code>{data.endpoint}</code>
            </p>
            <p className="text-sm text-muted-foreground">
              {data.public_url === null
                ? "Only this machine reaches it; set a public HTTPS URL in Settings for remote clients."
                : `Remote clients reach MIA at ${data.public_url}.`}
            </p>
          </section>
          <section className="space-y-3" aria-labelledby="mcp-create">
            <h2 id="mcp-create" className="text-lg font-semibold">
              New token
            </h2>
            {issued === null ? (
              <TokenCreateForm
                projects={data.projects}
                onCreated={(created) => {
                  setIssued(created);
                  void queryClient.invalidateQueries({ queryKey: MCP_QUERY_KEY });
                }}
              />
            ) : (
              <>
                <IssuedToken issued={issued} />
                <Button
                  variant="outline"
                  onClick={() => {
                    setIssued(null);
                  }}
                >
                  Done, hide the token
                </Button>
              </>
            )}
          </section>
          <section className="space-y-3" aria-labelledby="mcp-tokens">
            <h2 id="mcp-tokens" className="text-lg font-semibold">
              Tokens ({data.tokens.length})
            </h2>
            {data.tokens.length === 0 ? (
              <p className="text-muted-foreground">No token yet; MCP refuses every request.</p>
            ) : (
              <ul className="space-y-2" aria-label="Tokens">
                {data.tokens.map((token) => (
                  <TokenRow key={token.token_id} token={token} projects={data.projects} />
                ))}
              </ul>
            )}
          </section>
          <OAuthClientsSection />
          <RecentCalls tokens={data.tokens} />
        </>
      )}
    </section>
  );
}
