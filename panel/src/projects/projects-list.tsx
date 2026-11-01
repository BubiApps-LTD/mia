// SPDX-License-Identifier: AGPL-3.0-only

import { Link, useNavigate } from "@tanstack/react-router";
import { type SyntheticEvent, useState } from "react";

import type { ProjectInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { useProjects } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { splitList } from "@/lib/utils";
import { useProjectUpdate } from "@/projects/shared";

function appsLine(project: ProjectInfo): string {
  if (project.apps.length === 0) return "No apps yet";
  return project.apps
    .map((app) => `${app.name} (${app.platform === "ios" ? "iOS" : "Android"})`)
    .join(", ");
}

/** The Projects page (the panel's home): one card per project and the "New project" form. */
export function ProjectsList() {
  const projects = useProjects();
  return (
    <section className="space-y-6">
      <nav aria-label="Panel sections" className="flex gap-4 text-sm">
        <Link to="/connections" className="underline">
          Connections
        </Link>
        <Link to="/unassigned" className="underline">
          Unassigned
        </Link>
        <Link to="/data" className="underline">
          Data
        </Link>
        <Link to="/actions" className="underline">
          Actions
        </Link>
        <Link to="/agents" className="underline">
          MCP
        </Link>
        <Link to="/settings" className="underline">
          Settings
        </Link>
      </nav>
      <h1 className="text-2xl font-semibold">Projects</h1>
      {projects.isError ? <ErrorText>{projects.error.message}</ErrorText> : null}
      {projects.data === undefined ? null : projects.data.length === 0 ? (
        <p className="text-muted-foreground">No project yet. Create the first one below.</p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2" aria-label="Projects">
          {projects.data.map((project) => (
            <li key={project.project_id} className="rounded-md border border-border p-4">
              <h2 className="font-semibold">
                <Link
                  to="/projects/$projectId"
                  params={{ projectId: project.project_id }}
                  className="underline"
                >
                  {project.name}
                </Link>
              </h2>
              {project.aliases.length === 0 ? null : (
                <p className="text-sm text-muted-foreground">
                  Also called: {project.aliases.join(", ")}
                </p>
              )}
              <p className="text-sm">{appsLine(project)}</p>
            </li>
          ))}
        </ul>
      )}
      <NewProjectForm />
    </section>
  );
}

function NewProjectForm() {
  const client = useApi();
  const navigate = useNavigate();
  const update = useProjectUpdate();
  const [name, setName] = useState("");
  const [aliases, setAliases] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (name.trim() === "") {
      setError("Enter the project's name.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/projects", {
      body: { name: name.trim(), aliases: splitList(aliases) },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The project could not be created."));
      return;
    }
    update(data);
    void navigate({ to: "/projects/$projectId", params: { projectId: data.project.project_id } });
  }

  return (
    <form
      className="space-y-3 rounded-md border border-border p-4"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label="New project"
    >
      <h2 className="font-semibold">New project</h2>
      <p className="text-sm text-muted-foreground">
        Account-level connections you already have are reused; you only mark the part that belongs
        to the new project.
      </p>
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
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit">Create the project</Button>
    </form>
  );
}
