// SPDX-License-Identifier: AGPL-3.0-only

import { ChevronDown } from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import type { BindingCreate, BindingInfo, ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { SELECT_CLASS, SELECTOR_LABELS, useProjectUpdate } from "@/projects/shared";

type SelectorType = BindingCreate["selector_type"];
const SELECTOR_TYPES = Object.keys(SELECTOR_LABELS) as SelectorType[];

/**
 * The project's sources: which part of each connection belongs to it (an ad account on a shared account
 * connection, its RevenueCat project...). Only account-level connections and the project's own
 * project-level connections are offered (U-09).
 */
export function SourcesEditor({ detail }: { detail: ProjectDetail }) {
  const client = useApi();
  const update = useProjectUpdate();
  const projectId = detail.project.project_id;
  const [connection, setConnection] = useState(detail.connections[0]?.connection_id ?? "");
  const [selector, setSelector] = useState<SelectorType>("ad_account");
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const names = new Map(detail.connections.map((c) => [c.connection_id, c.display_name]));

  async function bind(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (connection === "" || value.trim() === "") {
      setError("Choose a connection and enter the part's ID.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/bindings", {
      params: { path: { project_id: projectId } },
      body: { connection_id: connection, selector_type: selector, selector_value: value.trim() },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The part could not be bound to this project."));
      return;
    }
    setValue("");
    update(data);
  }

  async function unbind(binding: BindingInfo) {
    setError(null);
    const { data, error: failure } = await client.DELETE("/api/projects/{project_id}/bindings", {
      params: {
        path: { project_id: projectId },
        query: {
          connection_id: binding.connection_id,
          selector_type: binding.selector_type as SelectorType,
          selector_value: binding.selector_value,
        },
      },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The binding could not be removed."));
      return;
    }
    update(data);
  }

  return (
    <div className="space-y-4">
      {detail.bindings.length === 0 ? (
        <p className="text-muted-foreground">No source is bound to this project yet.</p>
      ) : (
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Parts of connections that belong to this project</caption>
          <thead>
            <tr className="border-b border-border">
              <th scope="col" className="py-2">
                Connection
              </th>
              <th scope="col">Part</th>
              <th scope="col">ID</th>
              <th scope="col">Assigned</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {detail.bindings.map((b) => {
              const label =
                b.selector_type in SELECTOR_LABELS
                  ? SELECTOR_LABELS[b.selector_type as SelectorType]
                  : b.selector_type;
              return (
                <tr
                  key={`${b.connection_id}/${b.selector_type}/${b.selector_value}`}
                  className="border-b border-border"
                >
                  <td className="py-2">
                    {names.get(b.connection_id) ?? b.connection_id}{" "}
                    <span className="text-muted-foreground">({b.source})</span>
                  </td>
                  <td>{label}</td>
                  <td className="font-mono">{b.selector_value}</td>
                  <td>{b.method === "auto" ? "Automatic" : "By you"}</td>
                  <td className="text-right">
                    <Button
                      variant="outline"
                      size="sm"
                      aria-label={`Unbind ${label} ${b.selector_value}`}
                      onClick={() => void unbind(b)}
                    >
                      Unbind
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {detail.connections.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No connection is available to this project yet. Connect a source below; its dialog marks
          the part that belongs to this project.
        </p>
      ) : (
        <Collapsible>
          <CollapsibleTrigger asChild>
            <Button variant="outline" size="sm">
              <ChevronDown aria-hidden="true" />
              Bind a part by its ID
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent className="pt-3">
            <form
              className="space-y-3 rounded-md border border-border p-4"
              onSubmit={(event) => void bind(event)}
              noValidate
              aria-label="Bind a source"
            >
              <h3 className="font-semibold">Bind a source</h3>
              <Field label="Connection">
                {(id) => (
                  <select
                    id={id}
                    className={SELECT_CLASS}
                    value={connection}
                    onChange={(event) => {
                      setConnection(event.target.value);
                    }}
                  >
                    {detail.connections.map((c) => (
                      <option key={c.connection_id} value={c.connection_id}>
                        {c.display_name} ({c.source}, {c.level}-level)
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <Field label="Part">
                {(id) => (
                  <select
                    id={id}
                    className={SELECT_CLASS}
                    value={selector}
                    onChange={(event) => {
                      setSelector(event.target.value as SelectorType);
                    }}
                  >
                    {SELECTOR_TYPES.map((type) => (
                      <option key={type} value={type}>
                        {SELECTOR_LABELS[type]}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <Field
                label="Part ID"
                hint="The ID the source uses, for example act_1234 for an ad account."
              >
                {(id, hintId) => (
                  <Input
                    id={id}
                    aria-describedby={hintId}
                    autoComplete="off"
                    spellCheck={false}
                    value={value}
                    onChange={(event) => {
                      setValue(event.target.value);
                    }}
                  />
                )}
              </Field>
              <Button type="submit">Bind to this project</Button>
            </form>
          </CollapsibleContent>
        </Collapsible>
      )}
    </div>
  );
}
