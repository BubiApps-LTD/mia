// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { createContext, type ReactNode, type SyntheticEvent, useContext, useState } from "react";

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
import { PROJECT_TABS } from "@/shell/nav";
import { SourceCatalog } from "@/sources/source-catalog";

const ProjectContext = createContext<ProjectDetail | null>(null);

function useProjectDetail(): ProjectDetail {
  const detail = useContext(ProjectContext);
  if (detail === null) throw new Error("A project tab renders inside the project layout.");
  return detail;
}

/**
 * A project's page (P13.04): its name and the URL-backed tabs
 * `/projects/$projectId/{overview,sources,apps,repos,skan,settings}`; the tab's route renders below.
 */
export function ProjectLayout({ projectId, children }: { projectId: string; children: ReactNode }) {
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
  const { project: info } = project.data;
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">{info.name}</h1>
        {info.aliases.length === 0 ? null : (
          <p className="text-muted-foreground">Also called: {info.aliases.join(", ")}</p>
        )}
      </header>
      <nav aria-label="Project sections" className="border-b-2 border-border">
        <ul className="-mb-0.5 flex flex-wrap gap-1">
          {PROJECT_TABS.map(({ tab, label }) => (
            <li key={tab}>
              <Link
                to={`/projects/$projectId/${tab}`}
                params={{ projectId: info.project_id }}
                activeOptions={{ exact: true, includeHash: false, includeSearch: false }}
                className="inline-flex h-9 items-center border-b-2 border-transparent px-3 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-[current=page]:border-primary aria-[current=page]:text-foreground"
              >
                {label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      <ProjectContext.Provider value={project.data}>{children}</ProjectContext.Provider>
    </section>
  );
}

/** Overview tab: what the project holds; the full overview arrives with P13.08. */
export function ProjectOverviewTab() {
  const { project, bindings } = useProjectDetail();
  const sources = [...new Set(bindings.map((b) => b.source))].sort();
  return (
    <div className="space-y-6">
      {project.description === null ? null : <p>{project.description}</p>}
      <section className="space-y-2" aria-labelledby="overview-apps">
        <h2 id="overview-apps" className="text-lg font-semibold">
          Apps
        </h2>
        {project.apps.length === 0 ? (
          <p className="text-muted-foreground">
            No apps yet.{" "}
            <Link
              to="/projects/$projectId/apps"
              params={{ projectId: project.project_id }}
              className="underline"
            >
              Add an app
            </Link>
          </p>
        ) : (
          <ul className="space-y-1" aria-label="Apps of this project">
            {project.apps.map((app) => (
              <li key={app.app_id}>
                {app.name} ({app.platform === "ios" ? "iOS" : "Android"}) ·{" "}
                <span className="font-mono text-sm">{app.bundle_id ?? app.package_name}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="space-y-2" aria-labelledby="overview-sources">
        <h2 id="overview-sources" className="text-lg font-semibold">
          Sources
        </h2>
        {sources.length === 0 ? (
          <p className="text-muted-foreground">
            No source yet.{" "}
            <Link
              to="/projects/$projectId/sources"
              params={{ projectId: project.project_id }}
              className="underline"
            >
              Add a source
            </Link>
          </p>
        ) : (
          <ul className="flex flex-wrap gap-2" aria-label="Sources of this project">
            {sources.map((source) => (
              <li key={source} className="rounded-md border border-border px-2 py-1 text-sm">
                {source}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

export function ProjectSourcesTab() {
  const detail = useProjectDetail();
  return (
    <div className="space-y-6">
      <SourcesEditor detail={detail} />
      <section className="space-y-3" aria-labelledby="add-a-source">
        <h2 id="add-a-source" className="text-lg font-semibold">
          Add a source
        </h2>
        <SourceCatalog projectId={detail.project.project_id} />
      </section>
    </div>
  );
}

export function ProjectAppsTab() {
  return <AppsEditor detail={useProjectDetail()} />;
}

export function ProjectReposTab() {
  return <ReposEditor projectId={useProjectDetail().project.project_id} />;
}

export function ProjectSkanTab() {
  return <CvSchemasEditor detail={useProjectDetail()} />;
}

/** Settings tab: the project's name, aliases and description (ux-audit N-09). */
export function ProjectSettingsTab() {
  const detail = useProjectDetail();
  return <ProjectDetailsForm detail={detail} key={detail.project.project_id} />;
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
    <section className="max-w-xl space-y-3" aria-labelledby="project-settings">
      <h2 id="project-settings" className="text-lg font-semibold">
        Name and aliases
      </h2>
      <form className="space-y-3" onSubmit={(event) => void save(event)} noValidate>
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
    </section>
  );
}
