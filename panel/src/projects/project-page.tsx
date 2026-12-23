// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { createContext, type ReactNode, type SyntheticEvent, useContext, useState } from "react";

import { PublishBanner } from "@/components/publish-banner";
import { ErrorState, LoadingState, QueryFallback } from "@/components/states";
import type { ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  projectQueryKey,
  useActions,
  useConnections,
  useProject,
  useProjectMemory,
  useProjectRepos,
} from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { splitList } from "@/lib/utils";
import { AppsEditor } from "@/projects/apps-editor";
import { ConnectedSources } from "@/projects/connected-sources";
import { CvSchemasEditor } from "@/projects/cv-schemas-editor";
import {
  AppChip,
  AskYourAgent,
  AttentionList,
  FixLink,
  OverviewTiles,
  ReadyList,
  SourceRow,
  StatusLine,
} from "@/projects/overview-parts";
import {
  askQuestions,
  attentionItems,
  overviewTiles,
  pendingApprovals,
  projectConnections,
  projectSources,
  projectStatus,
  readyChecklist,
  statusRepeated,
  shownAliases,
  waitingSyncs,
} from "@/projects/overview-state";
import { MemorySettingsCard } from "@/projects/memory/memory-settings";
import { toReview } from "@/projects/memory/editing";
import { MemoryTab, type MemoryView } from "@/projects/memory/memory-tab";
import { Badge } from "@/components/ui/badge";
import { ReposEditor } from "@/projects/repos-editor";
import type { CitedRepoFile } from "@/projects/repo-source";
import { useProjectUpdate } from "@/projects/shared";
import { APPS_SECTIONS, PROJECT_TABS, projectTabOf } from "@/shell/nav";
import { SourceCatalog } from "@/sources/source-catalog";

const ProjectContext = createContext<ProjectDetail | null>(null);

function useProjectDetail(): ProjectDetail {
  const detail = useContext(ProjectContext);
  if (detail === null) throw new Error("A project tab renders inside the project layout.");
  return detail;
}

/**
 * A project's page (P13.04): its name and the URL-backed tabs
 * `/projects/$projectId/{overview,sources,apps,repos,skan,memory,settings}`; the tab's route renders below.
 */
export function ProjectLayout({ projectId, children }: { projectId: string; children: ReactNode }) {
  const project = useProject(projectId);
  // the path segment after the project ID: which tab (or Apps & code section) is open
  const section = useRouterState({ select: (s) => s.location.pathname.split("/")[3] });
  if (project.isError) {
    return (
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold">Project</h1>
        <ErrorState
          title="Couldn't load the project"
          message={project.error.message}
          onRetry={() => {
            void project.refetch();
          }}
        />
        <Link to="/projects" className="underline">
          All projects
        </Link>
      </section>
    );
  }
  if (project.data === undefined) return <LoadingState label="the project" shape="detail" />;
  const { project: info } = project.data;
  const appsSection = projectTabOf(section) === PROJECT_TABS[3];
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">{info.name}</h1>
        {shownAliases(info.name, info.aliases).length === 0 ? null : (
          <p className="text-muted-foreground">
            Also called: {shownAliases(info.name, info.aliases).join(", ")}
          </p>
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
                {...(tab === "apps" && appsSection ? { "aria-current": "page" as const } : {})}
                className="inline-flex h-9 items-center border-b-2 border-transparent px-3 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-[current=page]:border-primary aria-[current=page]:text-foreground"
              >
                {label}
                {tab === "memory" ? <ReviewCount projectId={info.project_id} /> : null}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      {appsSection ? <AppsSections projectId={info.project_id} /> : null}
      <ProjectContext.Provider value={project.data}>{children}</ProjectContext.Provider>
    </section>
  );
}

/** P24.05 (X-05): Apps, Repositories and SKAN as the sections of Apps & code, each its own URL. */
function AppsSections({ projectId }: { projectId: string }) {
  return (
    <nav aria-label="Apps & code sections">
      <ul className="flex flex-wrap gap-1">
        {APPS_SECTIONS.map(({ tab, label }) => (
          <li key={tab}>
            <Link
              to={`/projects/$projectId/${tab}`}
              params={{ projectId }}
              activeOptions={{ exact: true, includeHash: false, includeSearch: false }}
              className="inline-flex h-8 items-center rounded-md px-3 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-[current=page]:bg-muted aria-[current=page]:text-foreground"
            >
              {label}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** P19.04: the Memory tab's count of what waits for review (held writes, unconfirmed and stale notes). */
function ReviewCount({ projectId }: { projectId: string }) {
  const count = toReview(useProjectMemory(projectId).data);
  if (count === 0) return null;
  return (
    <>
      <Badge variant="info" className="ml-1.5" aria-hidden="true">
        {count}
      </Badge>
      <span className="sr-only">{`, ${String(count)} to review`}</span>
    </>
  );
}

/** P19.04: one line on the project Overview when the memory has something to review. */
function MemoryReviewLine({ projectId }: { projectId: string }) {
  const count = toReview(useProjectMemory(projectId).data);
  if (count === 0) return null;
  return (
    <Link
      to="/projects/$projectId/memory"
      params={{ projectId }}
      search={{ review: true }}
      className="text-sm font-medium text-primary underline-offset-4 hover:underline"
    >
      {`Memory: ${String(count)} to review`}
    </Link>
  );
}

/**
 * Overview tab (P13.08): the project's status, its apps (monogram + platform), its connected sources with
 * their state, the approvals waiting and what needs attention here. Setup and sync state only (U-01).
 */
export function ProjectOverviewTab() {
  const { project, warehouse } = useProjectDetail();
  const connections = useConnections();
  const actions = useActions("open");
  const projectId = project.project_id;
  const sources =
    connections.data === undefined ? undefined : projectSources(projectId, connections.data);
  const pending = pendingApprovals(projectId, actions.data);
  const items =
    connections.data === undefined
      ? []
      : attentionItems({ connections: connections.data, actions: actions.data, projectId }).filter(
          (item) => item.key !== "approvals",
        );
  const waiting = connections.data === undefined ? [] : waitingSyncs(connections.data, projectId);
  const status = sources === undefined ? undefined : projectStatus(project, sources);
  const repos = useProjectRepos(projectId);
  const memory = useProjectMemory(projectId);
  const ready = readyChecklist({
    projectId,
    apps: project.apps.length,
    connections: connections.data,
    repos: repos.data,
    memory: memory.data?.usage,
  });
  return (
    <div className="space-y-8">
      {project.description === null ? null : <p>{project.description}</p>}
      <PublishBanner warehouse={warehouse} />
      <QueryFallback query={connections} label="sources" />
      {status === undefined ? null : (
        <div className="flex flex-wrap items-center gap-3">
          {/* P13.31: the same state is said once, by the list below when it says it */}
          {statusRepeated(status, items, waiting) ? null : <StatusLine status={status} />}
          {pending > 0 ? (
            <Link
              to="/actions"
              className="text-sm font-medium text-primary underline-offset-4 hover:underline"
            >
              {pending === 1
                ? "1 ad change waits for your approval"
                : `${String(pending)} ad changes wait for your approval`}
            </Link>
          ) : null}
        </div>
      )}
      <OverviewTiles
        tiles={overviewTiles({
          projectId,
          connections: connections.data,
          repos: repos.data,
          memory: memory.data?.usage,
          pending,
        })}
      />
      {connections.data === undefined ? null : <AttentionList items={items} waiting={waiting} />}
      <MemoryReviewLine projectId={projectId} />
      {ready === null ? null : <ReadyList items={ready} />}
      <section className="space-y-3" aria-labelledby="overview-apps">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="overview-apps" className="text-lg font-semibold">
            Apps
          </h2>
          {project.apps.length === 0 ? null : (
            <FixLink target={{ to: "/projects/$projectId/apps", projectId }}>Manage apps</FixLink>
          )}
        </div>
        {project.apps.length === 0 ? (
          <Empty className="border border-dashed border-border md:p-6">
            <EmptyHeader>
              <EmptyTitle>No apps yet</EmptyTitle>
              <EmptyDescription>
                Add the iOS and Android apps of this project so its data can be matched to them.
              </EmptyDescription>
            </EmptyHeader>
            <EmptyContent>
              <FixLink target={{ to: "/projects/$projectId/apps", projectId }}>Add app</FixLink>
            </EmptyContent>
          </Empty>
        ) : (
          <ul className="space-y-2" aria-label="Apps of this project">
            {project.apps.map((app) => (
              <li key={app.app_id} className="flex flex-wrap items-center gap-3">
                <AppChip app={app} />
                <span className="font-mono text-sm text-muted-foreground">
                  {app.bundle_id ?? app.package_name}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="space-y-3" aria-labelledby="overview-sources">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="overview-sources" className="text-lg font-semibold">
            Sources
          </h2>
          {sources === undefined || sources.length === 0 ? null : (
            <FixLink target={{ to: "/projects/$projectId/sources", projectId }}>
              Manage sources
            </FixLink>
          )}
        </div>
        {sources === undefined ? null : sources.length === 0 ? (
          <Empty className="border border-dashed border-border md:p-6">
            <EmptyHeader>
              <EmptyTitle>No source connected</EmptyTitle>
              <EmptyDescription>
                Connect a store, ad network or revenue source so your agent has data to read.
              </EmptyDescription>
            </EmptyHeader>
            <EmptyContent>
              <FixLink target={{ to: "/projects/$projectId/sources", projectId }}>
                Connect a source
              </FixLink>
            </EmptyContent>
          </Empty>
        ) : (
          <ul className="space-y-2" aria-label="Sources of this project">
            {sources.map((source) => (
              <li key={source.source}>
                <SourceRow source={source} />
              </li>
            ))}
          </ul>
        )}
      </section>
      <AskYourAgent questions={askQuestions(project.name)} />
    </div>
  );
}

/**
 * Sources tab (P13.20): what is connected to this project, then the catalog of the sources not listed
 * there. Managing a listed source opens its provider dialog from its row.
 */
export function ProjectSourcesTab() {
  const detail = useProjectDetail();
  const connections = useConnections();
  const projectId = detail.project.project_id;
  const listed =
    connections.data === undefined
      ? []
      : [...new Set(projectConnections(projectId, connections.data).map((c) => c.source))];
  return (
    <div className="space-y-6">
      <ConnectedSources detail={detail} />
      <section className="space-y-3" aria-labelledby="add-a-source">
        <h2 id="add-a-source" className="text-lg font-semibold">
          Add more sources
        </h2>
        <SourceCatalog projectId={projectId} exclude={listed} />
      </section>
    </div>
  );
}

export function ProjectAppsTab() {
  return <AppsEditor detail={useProjectDetail()} />;
}

export function ProjectReposTab({ cited }: { cited?: CitedRepoFile | undefined } = {}) {
  return <ReposEditor projectId={useProjectDetail().project.project_id} cited={cited} />;
}

export function ProjectSkanTab() {
  return <CvSchemasEditor detail={useProjectDetail()} />;
}

/**
 * Memory tab (P19.01): the project's memory index and the reader of the note in `?note=`; P24.05 adds the
 * Brief, Runlog and History views (`?view=`).
 */
export function ProjectMemoryTab({
  note,
  edit = false,
  kind,
  history = false,
  review = false,
  view,
}: {
  note: string | undefined;
  edit?: boolean;
  kind?: string | undefined;
  history?: boolean;
  review?: boolean;
  view?: MemoryView | undefined;
}) {
  const { project } = useProjectDetail();
  return (
    <MemoryTab
      projectId={project.project_id}
      note={note}
      edit={edit}
      kind={kind}
      history={history}
      review={review}
      view={view}
      key={project.project_id}
    />
  );
}

/** Settings tab: the project's name, aliases and description (ux-audit N-09), its Memory settings (P19.05)
 * and "Delete project". */
export function ProjectSettingsTab() {
  const detail = useProjectDetail();
  return (
    <div className="space-y-8">
      <ProjectDetailsForm detail={detail} key={detail.project.project_id} />
      <MemorySettingsCard
        projectId={detail.project.project_id}
        key={`memory-${detail.project.project_id}`}
      />
      <DeleteProject detail={detail} key={`delete-${detail.project.project_id}`} />
    </div>
  );
}

/**
 * "Delete project" (P12.17, R-28, KR9) in a danger-zone card: the confirm is enabled only once the
 * project's name is typed. Everything MIA keeps about the project goes, including its ad change history
 * and its own connections' saved keys; raw synced files stay (U-04).
 */
function DeleteProject({ detail }: { detail: ProjectDetail }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { project } = detail;
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const own = detail.connections.filter((c) => c.level === "project").map((c) => c.display_name);
  const matches = typed.trim() === project.name;

  async function remove() {
    setError(null);
    const { data, error: failure } = await client.DELETE("/api/projects/{project_id}", {
      params: { path: { project_id: project.project_id } },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The project could not be deleted."));
      return;
    }
    await navigate({ to: "/projects" });
    queryClient.removeQueries({ queryKey: projectQueryKey(project.project_id) });
    void queryClient.invalidateQueries();
  }

  return (
    <section
      className="max-w-xl space-y-3 rounded-md border border-destructive/60 p-4"
      aria-labelledby="project-danger"
    >
      <h2 id="project-danger" className="text-lg font-semibold">
        Danger zone
      </h2>
      <p className="text-sm">
        Delete {project.name}: MIA removes the project, its apps, assignments and ad change history
        {own.length === 0
          ? ""
          : `, and its own connections (${own.join(", ")}) with their saved keys`}
        . Raw synced files stay on disk; your agent no longer sees this project&apos;s data.
      </p>
      <AlertDialog
        onOpenChange={() => {
          setTyped("");
        }}
      >
        <AlertDialogTrigger asChild>
          <Button variant="destructive">Delete project</Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {project.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              This can&apos;t be undone. MIA deletes the project with its apps, assignments,
              repositories, conversion value schemas and ad change history
              {own.length === 0 ? "" : `, and deletes ${own.join(", ")} with its saved keys`}.
              Connections other projects can use stay. Type its name below to confirm.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <Field label="Type the project's name">
            {(id) => (
              <Input
                id={id}
                autoComplete="off"
                value={typed}
                onChange={(event) => {
                  setTyped(event.target.value);
                }}
              />
            )}
          </Field>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={!matches}
              onClick={() => void remove()}
            >
              Delete project
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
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
    <section className="max-w-xl space-y-3" aria-labelledby="project-settings">
      {/* the heading names all three fields below it (P13.32) */}
      <h2 id="project-settings" className="text-lg font-semibold">
        Name and description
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
        <Field label="Description (optional)" hint="A sentence your agent sees about this project.">
          {(id, hintId) => (
            <Input
              id={id}
              aria-describedby={hintId}
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
              }}
            />
          )}
        </Field>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        {saved ? <p role="status">Saved.</p> : null}
        <Button type="submit">Save project</Button>
      </form>
    </section>
  );
}
