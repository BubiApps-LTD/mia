// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { type SyntheticEvent, useEffect, useState } from "react";

import type { ConnectionSummary, DiscoveredPartInfo, ProjectInfo } from "@/api/client";
import { ErrorText, Field } from "@/components/form";
import { ListSearch, NoMatches } from "@/components/list-search";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  assignableProjects,
  discoveredSearchTexts,
  discoveredText,
  type Discovery,
  partKey,
} from "@/connections/checks";
import { matchesQuery } from "@/hooks/use-search-pages";
import { SELECT_CLASS } from "@/projects/shared";

/**
 * "Assign to a project": pick a part the credential sees and the project it belongs to. Discovery runs
 * when the dialog opens unless it already ran. A part already in a project is not offered again.
 */
export function AssignDialog({
  connection,
  projects,
  discovery,
  initialPart,
  onClose,
}: {
  connection: ConnectionSummary;
  projects: readonly ProjectInfo[];
  discovery: Discovery;
  initialPart: DiscoveredPartInfo | null;
  onClose: () => void;
}) {
  const choices = assignableProjects(connection, projects);
  const free = (discovery.parts ?? []).filter((p) => p.project_id === null);
  const [partValue, setPartValue] = useState(initialPart === null ? "" : partKey(initialPart));
  // P11.28: a long list of free parts is searched by name, label, ID or detail
  const [query, setQuery] = useState("");
  const [projectId, setProjectId] = useState(choices[0]?.project_id ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const { parts, busy, run } = discovery;

  useEffect(() => {
    if (parts === null && !busy) void run();
    // run once when the dialog opens without a discovery
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const shown = free.filter((p) =>
    matchesQuery(query, discoveredSearchTexts(connection.source, p)),
  );
  const selected = shown.find((p) => partKey(p) === partValue) ?? shown[0];

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (selected === undefined || projectId === "") {
      setError("Choose what to assign and the project.");
      return;
    }
    setSaving(true);
    const reason = await discovery.assign(selected, projectId);
    setSaving(false);
    if (reason !== null) {
      setError(reason);
      return;
    }
    onClose();
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Assign to a project</DialogTitle>
          <DialogDescription>
            Choose what belongs to which project. Its data then goes to that project only.
          </DialogDescription>
        </DialogHeader>
        {choices.length === 0 ? (
          <div className="space-y-2 text-sm">
            <p>There is no project to assign to yet.</p>
            <Button asChild variant="outline">
              <Link to="/projects" hash="new-project">
                Create project
              </Link>
            </Button>
          </div>
        ) : busy && parts === null ? (
          <p role="status" className="text-sm">
            Looking for accounts and apps…
          </p>
        ) : discovery.failure !== null || discovery.error !== null ? (
          <div className="space-y-2 text-sm">
            {discovery.error === null ? null : <ErrorText>{discovery.error}</ErrorText>}
            {discovery.failure === null ? null : (
              <p role="alert" className="font-medium text-destructive">
                {discovery.failure.reason}
              </p>
            )}
            <p>
              You can still assign an account or app by its ID on the project&apos;s{" "}
              <Link to="/projects/$projectId/sources" params={{ projectId }} className="underline">
                Sources tab
              </Link>
              .
            </p>
          </div>
        ) : free.length === 0 ? (
          <p className="text-sm">Everything this credential sees is already in a project.</p>
        ) : (
          <form
            className="space-y-4"
            noValidate
            aria-label="Assign to a project"
            onSubmit={(event) => void submit(event)}
          >
            <ListSearch query={query} onChange={setQuery} />
            {shown.length === 0 ? <NoMatches query={query} /> : null}
            <Field label="What to assign">
              {(id) => (
                <select
                  id={id}
                  className={SELECT_CLASS}
                  value={selected === undefined ? "" : partKey(selected)}
                  disabled={shown.length === 0}
                  onChange={(event) => {
                    setPartValue(event.target.value);
                  }}
                >
                  {shown.map((p) => (
                    <option key={partKey(p)} value={partKey(p)}>
                      {discoveredText(connection.source, p)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field label="Project">
              {(id) => (
                <select
                  id={id}
                  className={SELECT_CLASS}
                  value={projectId}
                  disabled={choices.length === 1}
                  onChange={(event) => {
                    setProjectId(event.target.value);
                  }}
                >
                  {choices.map((p) => (
                    <option key={p.project_id} value={p.project_id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            {error === null ? null : <ErrorText>{error}</ErrorText>}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" disabled={saving || selected === undefined}>
                Assign
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
