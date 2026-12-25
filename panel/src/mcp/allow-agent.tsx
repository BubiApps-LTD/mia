// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import { errorMessage, useApi } from "@/api/context";
import { MCP_QUERY_KEY, useMcpTab } from "@/api/queries";
import { ErrorText } from "@/components/form";
import { QueryFallback } from "@/components/states";
import { Button } from "@/components/ui/button";
import { PERMISSION_NAMES } from "@/mcp/clients";

type Scope = keyof typeof PERMISSION_NAMES;

/** "Allow the agent on this machine" folded away under its summary (P24.11, P24.59). */
/** P24.79: the local agent grant never holds Suggest ad changes (U-02); the agent asks for it later. */
export const ALLOW_AGENT_PROPOSE_NOTE =
  "Suggesting ad changes is not part of this access: your agent asks for it later, and you confirm it on Agents & access with its own token.";

export function AllowAgentDetails() {
  return (
    <details className="text-sm">
      <summary className="cursor-pointer">Allow the agent on this machine</summary>
      <AllowAgent onNext={() => undefined} />
    </details>
  );
}

/**
 * "Allow this agent" (P21.08, ADR-0058): the local agent grant the `agent-header` helper mints tokens from.
 * The `setup` preset is pre-selected; a permission can be removed, never added beyond it, and Suggest ad
 * changes and Administer are never offered. The grant is listed on the Agents page, where it can be revoked.
 */
export function AllowAgent({ onNext }: { onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const tab = useMcpTab();
  const [scopes, setScopes] = useState<Scope[] | null>(null);
  const [allProjects, setAllProjects] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (tab.data === undefined) return <QueryFallback query={tab} label="the agent permissions" />;
  const offered: Scope[] = tab.data.presets.find((p) => p.id === "setup")?.scopes ?? [];
  const chosen = scopes ?? offered;
  const projects = tab.data.projects;

  async function allow(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (chosen.length === 0) {
      setError("Choose at least one permission, or skip this step.");
      return;
    }
    if (!allProjects && selected.length === 0) {
      setError("Choose at least one project, or keep all projects.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.PUT("/api/mcp/agent-grant", {
      body: { scopes: chosen, projects: allProjects ? null : selected },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The agent could not be allowed."));
      return;
    }
    queryClient.setQueryData(MCP_QUERY_KEY, data);
    onNext();
  }

  return (
    <form className="space-y-4" onSubmit={(event) => void allow(event)} noValidate>
      <h2 className="text-lg font-semibold">Allow this agent</h2>
      <p>
        The agent on this machine reaches MIA by running agent-header. Allow it once here and its
        tokens get exactly these permissions; you can revoke it on the Agents page.
      </p>
      <p>{ALLOW_AGENT_PROPOSE_NOTE}</p>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Permissions</legend>
        {offered.map((scope) => (
          <label key={scope} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={chosen.includes(scope)}
              onChange={(e) => {
                const on = e.target.checked;
                setScopes(offered.filter((s) => (s === scope ? on : chosen.includes(s))));
              }}
            />
            {PERMISSION_NAMES[scope]}
          </label>
        ))}
      </fieldset>
      {projects.length === 0 ? null : (
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">Projects</legend>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="agent-projects"
              checked={allProjects}
              onChange={() => {
                setAllProjects(true);
              }}
            />
            All projects
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="agent-projects"
              checked={!allProjects}
              onChange={() => {
                setAllProjects(false);
              }}
            />
            Only some projects
          </label>
          {allProjects
            ? null
            : projects.map((project) => (
                <label key={project.project_id} className="ml-6 flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={selected.includes(project.project_id)}
                    onChange={(e) => {
                      const on = e.target.checked;
                      setSelected(
                        on
                          ? [...selected, project.project_id]
                          : selected.filter((id) => id !== project.project_id),
                      );
                    }}
                  />
                  {project.name}
                </label>
              ))}
        </fieldset>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          Allow this agent
        </Button>
        <Button type="button" variant="outline" onClick={onNext}>
          Not now
        </Button>
      </div>
    </form>
  );
}
