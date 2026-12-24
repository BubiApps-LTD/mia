// SPDX-License-Identifier: AGPL-3.0-only

import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { BoxesIcon, ChevronRightIcon, PlusIcon, ShieldCheckIcon } from "lucide-react";
import { type SyntheticEvent, useId, useState } from "react";

import type { ProjectInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  useActions,
  useConnections,
  useMcpTab,
  useProjects,
  useSetupState,
  useUnassigned,
} from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { splitList } from "@/lib/utils";
import { AppChip, AttentionList, SetupChecklist, StatusLine } from "@/projects/overview-parts";
import {
  attentionItems,
  pendingApprovals,
  type ProjectSource,
  projectSources,
  projectStatus,
  setupChecklist,
  shownAliases,
  waitingSyncs,
} from "@/projects/overview-state";
import { useProjectUpdate } from "@/projects/shared";
import { ProviderMark } from "@/sources/provider-mark";
import { finishLaterStep } from "@/setup/finish-later";
import { isProviderId } from "@/sources/shared";

/** The Projects page (the panel's home, P13.08): setup checklist, problems to fix, project cards, "New project". */
export function ProjectsList() {
  const projects = useProjects();
  const setup = useSetupState(true);
  const connections = useConnections();
  const mcp = useMcpTab();
  const actions = useActions("open");
  const unassigned = useUnassigned();
  const list = projects.data;
  const connected = connections.data;
  // the checklist and the cards read the same state; until it is all here neither claims anything
  const checklist =
    list === undefined ||
    connected === undefined ||
    setup.data === undefined ||
    mcp.data === undefined
      ? null
      : setupChecklist({
          setup: setup.data,
          projects: list,
          connections: connected,
          mcp: mcp.data,
          resume: finishLaterStep(),
        });
  return (
    <section className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Projects</h1>
        {list === undefined || list.length === 0 ? null : (
          <Button asChild variant="outline">
            <Link to="/projects" hash="new-project">
              <PlusIcon aria-hidden="true" />
              New project
            </Link>
          </Button>
        )}
      </div>
      {projects.isError && list === undefined ? (
        <ErrorState
          title="Couldn't load projects"
          error={projects.error}
          failedAt={projects.errorUpdatedAt}
          onRetry={() => {
            void projects.refetch();
          }}
        />
      ) : null}
      {connections.isError && connected === undefined ? (
        <ErrorState
          title="Couldn't load connections"
          error={connections.error}
          failedAt={connections.errorUpdatedAt}
          onRetry={() => {
            void connections.refetch();
          }}
        />
      ) : null}
      {checklist === null ? null : <SetupChecklist items={checklist} />}
      {connected === undefined ? null : (
        <AttentionList
          items={attentionItems({
            connections: connected,
            actions: actions.data,
            unassigned: unassigned.data,
          })}
          waiting={waitingSyncs(connected)}
          unchecked={[
            ...(projects.isError ? ["projects"] : []),
            ...(actions.isError ? ["approvals"] : []),
            ...(unassigned.isError ? ["unassigned items"] : []),
          ]}
          pending={projects.isPending || actions.isPending || unassigned.isPending}
        />
      )}
      {projects.data === undefined ? (
        projects.isError ? null : (
          <LoadingState label="projects" shape="cards" />
        )
      ) : projects.data.length === 0 ? (
        <EmptyState
          icon={BoxesIcon}
          title="Create your first project"
          ask="Ask your agent to set up MIA for your apps; it creates the projects."
          steps={[
            <Button key="new" asChild>
              <Link to="/projects" hash="new-project">
                New project
              </Link>
            </Button>,
            <Link key="agent" to="/agents" className="font-medium text-primary underline">
              Connect your agent
            </Link>,
          ]}
        >
          A project groups the apps whose data your agent should see together.
        </EmptyState>
      ) : (
        <section aria-labelledby="your-projects" className="space-y-3">
          <h2 id="your-projects" className="text-lg font-semibold">
            Your projects
          </h2>
          <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-label="Projects">
            {projects.data.map((project) => (
              <ProjectCard
                key={project.project_id}
                project={project}
                sources={
                  connected === undefined
                    ? undefined
                    : projectSources(project.project_id, connected)
                }
                pending={pendingApprovals(project.project_id, actions.data)}
              />
            ))}
          </ul>
        </section>
      )}
      <NewProjectDialog />
    </section>
  );
}

/** Marks shown on a card before the rest is summed up as "+N". */
const MAX_MARKS = 6;

function ProjectCard({
  project,
  sources,
  pending,
}: {
  project: ProjectInfo;
  sources: ProjectSource[] | undefined;
  pending: number;
}) {
  const statusId = useId();
  const shown = sources?.slice(0, MAX_MARKS) ?? [];
  const more = (sources?.length ?? 0) - shown.length;
  return (
    // V-40: the whole card opens the project (the name's link covers it), with a hover lift and a chevron
    <li className="relative flex flex-col gap-3 rounded-xl border border-border bg-card p-4 transition-shadow focus-within:ring-2 focus-within:ring-ring hover:border-input hover:shadow-md">
      <h3 className="flex items-center justify-between gap-2 text-base font-semibold">
        <Link
          to="/projects/$projectId/overview"
          params={{ projectId: project.project_id }}
          aria-describedby={sources === undefined ? undefined : statusId}
          className="after:absolute after:inset-0 after:rounded-xl after:content-[''] focus-visible:outline-none"
          data-card-link=""
        >
          {project.name}
        </Link>
        <ChevronRightIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
      </h3>
      {shownAliases(project.name, project.aliases).length === 0 ? null : (
        <p className="truncate text-sm text-muted-foreground">
          Also called: {shownAliases(project.name, project.aliases).join(", ")}
        </p>
      )}
      {project.apps.length === 0 ? (
        <p className="text-sm text-muted-foreground">No apps yet</p>
      ) : (
        <ul className="flex flex-col gap-2" aria-label={`Apps of ${project.name}`}>
          {project.apps.map((app) => (
            <li key={app.app_id} className="text-sm">
              <AppChip app={app} size="sm" />
            </li>
          ))}
        </ul>
      )}
      {shown.length === 0 ? null : (
        // above the card's link, so each mark can be hovered and focused (V-11). P13.28 (R-16): every
        // mark is named with its source and state ("RevenueCat: Data available") for assistive
        // technology, and the same words show in a tooltip on hover and keyboard focus.
        <TooltipProvider delayDuration={200}>
          <ul
            className="relative z-10 flex w-fit flex-wrap items-center gap-1.5"
            aria-label={`Sources of ${project.name}`}
          >
            {shown.map((source) => {
              const text = `${source.name}: ${source.state.text}`;
              return (
                <li key={source.source}>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span
                        role="img"
                        aria-label={text}
                        tabIndex={0}
                        className="inline-flex rounded-lg focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                        data-source-mark={source.source}
                      >
                        {isProviderId(source.source) ? (
                          <ProviderMark provider={source.source} title={null} />
                        ) : (
                          <span aria-hidden="true" className="text-sm">
                            {source.name}
                          </span>
                        )}
                      </span>
                    </TooltipTrigger>
                    <TooltipContent>{text}</TooltipContent>
                  </Tooltip>
                </li>
              );
            })}
            {more > 0 ? (
              <li className="text-sm text-muted-foreground">
                <span aria-hidden="true">+{more}</span>
                <span className="sr-only">{`and ${String(more)} more`}</span>
              </li>
            ) : null}
          </ul>
        </TooltipProvider>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-2">
        {sources === undefined ? null : (
          <StatusLine id={statusId} status={projectStatus(project, sources)} />
        )}
        {pending > 0 ? (
          <Badge variant="info">
            <ShieldCheckIcon aria-hidden="true" />
            {pending === 1 ? "1 waiting for approval" : `${String(pending)} waiting for approval`}
          </Badge>
        ) : null}
      </div>
    </li>
  );
}

/** "New project" as a dialog (U-35), opened by the `#new-project` link from the page, the switcher and the checklist. */
function NewProjectDialog() {
  const hash = useRouterState({ select: (state) => state.location.hash });
  const navigate = useNavigate();
  const open = hash === "new-project";
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) void navigate({ to: "/projects", hash: "" });
      }}
    >
      <DialogContent>{open ? <NewProjectForm /> : null}</DialogContent>
    </Dialog>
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
    void navigate({
      to: "/projects/$projectId/overview",
      params: { projectId: data.project.project_id },
    });
  }

  return (
    <form
      id="new-project"
      className="space-y-3"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label="New project"
    >
      <DialogHeader>
        <DialogTitle>New project</DialogTitle>
        <DialogDescription>
          Shared connections you already have are reused; you only assign the accounts or apps that
          belong to the new project.
        </DialogDescription>
      </DialogHeader>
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
      <Field
        label="Other project names (optional)"
        hint="Other names you might use when asking your agent, separated by commas."
      >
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
      <DialogFooter>
        <Button type="submit">Create project</Button>
      </DialogFooter>
    </form>
  );
}
