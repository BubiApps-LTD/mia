// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { type KeyboardEvent, type SyntheticEvent, useId, useRef, useState } from "react";

import type { ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { useProject } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { splitList } from "@/lib/utils";
import { AppsEditor } from "@/projects/apps-editor";
import { CvSchemasEditor } from "@/projects/cv-schemas-editor";
import { ReposEditor } from "@/projects/repos-editor";
import { useProjectUpdate } from "@/projects/shared";
import { SourcesEditor } from "@/projects/sources-editor";
import { SourceCards } from "@/sources/source-cards";

const TABS = ["Apps", "Sources", "Repos", "SKAN schemas"] as const;
type Tab = (typeof TABS)[number];

export function ProjectPage({ projectId }: { projectId: string }) {
  const project = useProject(projectId);
  if (project.isError) {
    return (
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold">Project</h1>
        <ErrorText>{project.error.message}</ErrorText>
        <Link to="/" className="underline">
          All projects
        </Link>
      </section>
    );
  }
  if (project.data === undefined) return <p>Loading the project…</p>;
  return <ProjectView detail={project.data} />;
}

function ProjectView({ detail }: { detail: ProjectDetail }) {
  const [tab, setTab] = useState<Tab>("Apps");
  const ids = useId();
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const { project } = detail;

  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    const index = TABS.indexOf(tab);
    let next: number | null = null;
    if (event.key === "ArrowRight") next = (index + 1) % TABS.length;
    if (event.key === "ArrowLeft") next = (index + TABS.length - 1) % TABS.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = TABS.length - 1;
    if (next === null) return;
    event.preventDefault();
    setTab(TABS[next] ?? "Apps");
    tabs.current[next]?.focus();
  }

  return (
    <section className="space-y-6">
      <nav aria-label="Breadcrumb" className="text-sm">
        <Link to="/" className="underline">
          All projects
        </Link>
      </nav>
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">{project.name}</h1>
        {project.aliases.length === 0 ? null : (
          <p className="text-muted-foreground">Also called: {project.aliases.join(", ")}</p>
        )}
      </header>
      <ProjectDetailsForm detail={detail} key={project.project_id} />
      <div>
        <div role="tablist" aria-label="Project sections" className="flex gap-2" onKeyDown={onKey}>
          {TABS.map((name, index) => (
            <Button
              key={name}
              ref={(node) => {
                tabs.current[index] = node;
              }}
              role="tab"
              id={`${ids}-tab-${String(index)}`}
              aria-selected={tab === name}
              aria-controls={`${ids}-panel-${String(index)}`}
              tabIndex={tab === name ? 0 : -1}
              variant={tab === name ? "default" : "ghost"}
              onClick={() => {
                setTab(name);
              }}
            >
              {name}
            </Button>
          ))}
        </div>
        <div
          role="tabpanel"
          id={`${ids}-panel-${String(TABS.indexOf(tab))}`}
          aria-labelledby={`${ids}-tab-${String(TABS.indexOf(tab))}`}
          tabIndex={0}
          className="pt-4"
        >
          {tab === "Apps" ? <AppsEditor detail={detail} /> : null}
          {tab === "Sources" ? (
            <div className="space-y-8">
              <SourcesEditor detail={detail} />
              <section className="space-y-3" aria-label="Connect a source">
                <p className="font-medium">Connect a source</p>
                <SourceCards projectId={detail.project.project_id} />
              </section>
            </div>
          ) : null}
          {tab === "Repos" ? <ReposEditor projectId={detail.project.project_id} /> : null}
          {tab === "SKAN schemas" ? <CvSchemasEditor detail={detail} /> : null}
        </div>
      </div>
    </section>
  );
}

function ProjectDetailsForm({ detail }: { detail: ProjectDetail }) {
  const client = useApi();
  const update = useProjectUpdate();
  const { project } = detail;
  const [name, setName] = useState(project.name);
  const [aliases, setAliases] = useState(project.aliases.join(", "));
  const [description, setDescription] = useState(project.description ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setSaved(false);
    if (name.trim() === "") {
      setError("Enter the project's name.");
      return;
    }
    const { data, error: failure } = await client.PATCH("/api/projects/{project_id}", {
      params: { path: { project_id: project.project_id } },
      body: {
        name: name.trim(),
        aliases: splitList(aliases),
        description: description.trim() === "" ? null : description.trim(),
      },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The project could not be saved."));
      return;
    }
    update(data);
    setSaved(true);
  }

  return (
    <details className="rounded-md border border-border p-4">
      <summary className="cursor-pointer font-semibold">Edit name and aliases</summary>
      <form className="mt-3 space-y-3" onSubmit={(event) => void save(event)} noValidate>
        <Field label="Project name">
          {(id) => (
            <Input
              id={id}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Aliases" hint="Other names your agent may use for it, separated by commas.">
          {(id, hintId) => (
            <Input
              id={id}
              aria-describedby={hintId}
              value={aliases}
              onChange={(event) => {
                setAliases(event.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Description">
          {(id) => (
            <Input
              id={id}
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
              }}
            />
          )}
        </Field>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        {saved ? <p role="status">Saved.</p> : null}
        <Button type="submit">Save</Button>
      </form>
    </details>
  );
}
