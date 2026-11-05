// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useId, useState } from "react";

import type { McpIssuedToken, McpTab, McpTokenInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type Permission = McpTokenInfo["scopes"][number];
type Project = McpTab["projects"][number];

const CLIENT_LABELS: Record<string, string> = {
  claude_code: "Claude Code",
  cursor: "Cursor",
  codex: "Codex",
  gemini_cli: "Gemini CLI",
};

const PERMISSION_LABELS: Record<Permission, string> = {
  read: "Read data: browse tables and run queries",
  propose:
    "Propose ad changes and request syncs. Each ad change requires your approval in the panel.",
};

const PERMISSION_ORDER: Permission[] = ["read", "propose"];
const NAME_MAX = 80;

/** A configuration block with a copy button; the region scrolls sideways and is reachable by keyboard. */
export function CopyBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <h4 className="font-medium">{label}</h4>
        <Button
          size="sm"
          variant="outline"
          aria-label={`Copy the ${label} configuration`}
          onClick={() => {
            void navigator.clipboard.writeText(text).then(() => {
              setCopied(true);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre
        tabIndex={0}
        role="region"
        aria-label={`${label} configuration`}
        className="overflow-x-auto rounded-md bg-muted p-3 text-xs focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        {text}
      </pre>
    </div>
  );
}

/** The token and the client snippets right after creation: the only time the token is shown. */
export function IssuedToken({ issued }: { issued: McpIssuedToken }) {
  return (
    <div className="space-y-4">
      <p role="note" className="rounded-md border border-border p-3 font-medium">
        Copy this token now. You cannot view it again after leaving this screen.
      </p>
      <p>
        Endpoint: <code>{issued.endpoint}</code>
      </p>
      <CopyBlock label="Token" text={issued.token} />
      {Object.entries(issued.snippets).map(([clientId, snippet]) => (
        <CopyBlock key={clientId} label={CLIENT_LABELS[clientId] ?? clientId} text={snippet} />
      ))}
    </div>
  );
}

/**
 * Create an MCP token: name, scopes and all or selected projects. The panel MCP tab and the setup wizard's
 * step 8 use this same form and route (`POST /api/mcp/tokens`).
 */
export function TokenCreateForm({
  projects,
  defaultName = "",
  onCreated,
}: {
  projects: Project[];
  defaultName?: string;
  onCreated: (issued: McpIssuedToken) => void;
}) {
  const client = useApi();
  const id = useId();
  const [name, setName] = useState(defaultName);
  const [scopes, setScopes] = useState<Permission[]>(["read"]);
  const [allProjects, setAllProjects] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (name.trim() === "") {
      setError("Give the token a name, for example the machine or the agent it is for.");
      return;
    }
    if (scopes.length === 0) {
      setError("Choose at least one permission.");
      return;
    }
    if (!allProjects && selected.length === 0) {
      setError("Choose at least one project, or allow all projects.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/mcp/tokens", {
      body: {
        name: name.trim(),
        scopes: PERMISSION_ORDER.filter((s) => scopes.includes(s)),
        projects: allProjects ? null : selected,
        user_level_tables: true,
      },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The token could not be created."));
      return;
    }
    onCreated(data);
  }

  return (
    <form className="space-y-4" onSubmit={(e) => void submit(e)} noValidate>
      <Field label="Token name" hint="Where the token is used, for example: laptop, CI.">
        {(fieldId, hintId) => (
          <Input
            id={fieldId}
            aria-describedby={hintId}
            maxLength={NAME_MAX}
            value={name}
            onChange={(e) => {
              setName(e.target.value);
            }}
          />
        )}
      </Field>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Permissions</legend>
        {PERMISSION_ORDER.map((scope) => (
          <label key={scope} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={scopes.includes(scope)}
              onChange={(e) => {
                const on = e.target.checked;
                setScopes((current) =>
                  on ? [...current, scope] : current.filter((s) => s !== scope),
                );
              }}
            />
            {PERMISSION_LABELS[scope]}
          </label>
        ))}
      </fieldset>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Projects</legend>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name={`${id}-projects`}
            checked={allProjects}
            onChange={() => {
              setAllProjects(true);
            }}
          />
          All projects (lets your agent compare apps)
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name={`${id}-projects`}
            checked={!allProjects}
            disabled={projects.length === 0}
            onChange={() => {
              setAllProjects(false);
            }}
          />
          Selected projects only
        </label>
        {allProjects ? null : (
          <ul className="space-y-1 pl-6" aria-label="Projects this token may read">
            {projects.map((project) => (
              <li key={project.project_id}>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={selected.includes(project.project_id)}
                    onChange={(e) => {
                      const on = e.target.checked;
                      setSelected((current) =>
                        on
                          ? [...current, project.project_id]
                          : current.filter((p) => p !== project.project_id),
                      );
                    }}
                  />
                  {project.name}
                </label>
              </li>
            ))}
          </ul>
        )}
      </fieldset>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit" disabled={busy}>
        Create token
      </Button>
    </form>
  );
}
