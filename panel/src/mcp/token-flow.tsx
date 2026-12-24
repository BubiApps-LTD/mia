// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useId, useState } from "react";

import type { McpIssuedToken, McpTab, McpTokenInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  DEFAULT_EXPIRY_DAYS,
  EXPIRY_CHOICES,
  EXPIRY_HINT,
  type ExpiryDays,
  expiryFromValue,
  expiryValue,
  PERMISSION_NAMES,
} from "@/mcp/clients";

type Permission = McpTokenInfo["scopes"][number];
type Project = McpTab["projects"][number];
type Preset = McpTab["presets"][number];

/** The third choice beside the server's presets: the checkboxes themselves (P20.04). */
const CUSTOM = "custom";

const PERMISSION_LABELS: Record<Permission, string> = {
  read: "Read data: browse tables and run queries",
  sync: "Request syncs: pull fresh data into MIA. Never changes anything at a source.",
  propose:
    "Suggest ad changes and request syncs. Each ad change waits for your approval in the panel.",
  memory:
    "Write project memory notes. Changes to confirmed notes wait for your approval. Needs Read data.",
  configure:
    "Change setup: projects, apps, assignments and data feeds. Never keys, tokens or ad-change approval.",
  secrets: "Send you a MIA page to type a source key. The agent never sees the key.",
  admin: "Manage agent tokens, OAuth clients, backups and retention.",
};

const PERMISSION_ORDER: Permission[] = [
  "read",
  "sync",
  "propose",
  "memory",
  "configure",
  "secrets",
  "admin",
];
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

/**
 * Create an MCP token: name, a preset or custom scopes, and all or selected projects. The panel MCP tab and
 * the setup wizard's step 8 use this same form and route (`POST /api/mcp/tokens`). It starts on the server's
 * default preset; ticking or unticking a permission switches to Custom (P20.04).
 */
export function TokenCreateForm({
  projects,
  presets,
  defaultPreset,
  defaultName = "",
  onCreated,
}: {
  projects: Project[];
  /** The presets of `GET /api/mcp` (`mia.mcp.tokens.TOKEN_PRESETS`), shared with MCP and the CLI. */
  presets: Preset[];
  /** The preset the form starts on: "Set up MIA with my agent", so the defaults can set MIA up (X-25). */
  defaultPreset: string;
  defaultName?: string;
  onCreated: (issued: McpIssuedToken) => void;
}) {
  const client = useApi();
  const id = useId();
  const [name, setName] = useState(defaultName);
  const initial = presets.find((p) => p.id === defaultPreset);
  const [preset, setPreset] = useState<string>(initial === undefined ? CUSTOM : initial.id);
  const [scopes, setScopes] = useState<Permission[]>(initial?.scopes ?? ["read"]);
  const [allProjects, setAllProjects] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  // P24.60 (OPS-03): 90 days by default, so no token silently lasts forever; Never stays a choice
  const [expiry, setExpiry] = useState<ExpiryDays | null>(DEFAULT_EXPIRY_DAYS);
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
        ...(expiry === null ? {} : { expires_in_days: expiry }),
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
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">What the agent may do</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {[
            ...presets.map((p) => ({
              id: p.id,
              label: p.label,
              hint: p.scopes.map((s) => PERMISSION_NAMES[s]).join(", "),
            })),
            { id: CUSTOM, label: "Custom", hint: "Choose the permissions below." },
          ].map((card) => (
            <label
              key={card.id}
              className="flex items-start gap-2 rounded-md border border-border p-3 text-sm has-[:checked]:border-primary"
            >
              <input
                type="radio"
                name={`${id}-preset`}
                className="mt-1"
                checked={preset === card.id}
                aria-describedby={`${id}-preset-${card.id}`}
                onChange={() => {
                  setPreset(card.id);
                  const chosen = presets.find((p) => p.id === card.id);
                  if (chosen !== undefined) setScopes(chosen.scopes);
                }}
              />
              <span>
                <span className="block font-medium">{card.label}</span>
                <span id={`${id}-preset-${card.id}`} className="block text-muted-foreground">
                  {card.hint}
                </span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Permissions</legend>
        {PERMISSION_ORDER.map((scope) => (
          <label key={scope} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={scopes.includes(scope)}
              onChange={(e) => {
                const on = e.target.checked;
                setPreset(CUSTOM);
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
      <Field label="Expires" hint={EXPIRY_HINT}>
        {(fieldId, hintId) => (
          <NativeSelect
            id={fieldId}
            aria-describedby={hintId}
            value={expiryValue(expiry)}
            onChange={(e) => {
              setExpiry(expiryFromValue(e.target.value));
            }}
          >
            {EXPIRY_CHOICES.map((choice) => (
              <NativeSelectOption key={choice.label} value={expiryValue(choice.days)}>
                {choice.label}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit" disabled={busy}>
        Create token
      </Button>
    </form>
  );
}
