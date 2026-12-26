// SPDX-License-Identifier: AGPL-3.0-only

import { useNavigate } from "@tanstack/react-router";
import { useQueries } from "@tanstack/react-query";
import { Command } from "cmdk";
import { SearchIcon } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { errorMessage, useApi } from "@/api/context";
import { memoryQueryKey, useConnections, useProjects } from "@/api/queries";
import type { MemoryOverview } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Kbd, KbdGroup } from "@/components/ui/kbd";
import type { NeedsYouLink } from "@/home/needs-you";
import { useNeedsYou } from "@/home/use-needs-you";
import {
  GO_TARGETS,
  goTargetFor,
  isTypingTarget,
  PALETTE_ACTIONS,
  type PaletteAction,
  paletteMatch,
  SEQUENCE_MS,
} from "@/shell/palette";
import { PROJECT_TABS, SETTINGS_PAGES } from "@/shell/nav";
import { useThemePreference } from "@/theme/theme";

// P24.08 (docs/panel/panel.md#command-palette): Ctrl K or ⌘ K opens the palette from any signed-in page;
// G then a letter opens a page without it. Groups: Needs you, Actions, Go to, Search. Every entry opens a
// page or switches the theme; none approves, applies or reveals a secret (U-02, U-08). R-MCP: no route.

const GROUP_HEADING =
  "[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-muted-foreground";
const ITEM =
  "flex min-w-0 cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-none select-none data-[selected=true]:bg-accent data-[selected=true]:text-accent-foreground";

/** The palette and the G-key sequences, mounted once in the app shell. */
export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const pendingG = useRef<number | null>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        pendingG.current = null;
        setOpen((was) => !was);
        return;
      }
      if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
      if (isTypingTarget(event.target)) return;
      const now = Date.now();
      if (pendingG.current !== null && now - pendingG.current <= SEQUENCE_MS) {
        pendingG.current = null;
        const target = goTargetFor(event.key);
        if (target === undefined) return; // G then an unknown key does nothing
        event.preventDefault();
        void navigate({ to: target.to });
        return;
      }
      pendingG.current = event.key.toLowerCase() === "g" && !event.shiftKey ? now : null;
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
    };
  }, [navigate]);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button type="button" variant="outline" size="sm" className="text-muted-foreground">
          <SearchIcon aria-hidden="true" />
          <span className="max-sm:sr-only">Search</span>
          <KbdGroup className="max-sm:hidden" aria-hidden="true">
            <Kbd>Ctrl</Kbd>
            <Kbd>K</Kbd>
          </KbdGroup>
        </Button>
      </DialogTrigger>
      <DialogContent showCloseButton={false} className="overflow-hidden p-0 sm:max-w-xl">
        <DialogTitle className="sr-only">Command palette</DialogTitle>
        <DialogDescription className="sr-only">
          Type to search pages, projects, connections and notes. Enter opens the selected entry.
        </DialogDescription>
        {open ? (
          <PaletteBody
            close={() => {
              setOpen(false);
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function PaletteBody({ close }: { close: () => void }) {
  const navigate = useNavigate();
  const [, choose] = useThemePreference();
  const needs = useNeedsYou();
  const projects = useProjects();
  const connections = useConnections();
  const notes = useNoteTitles(projects.data ?? []);

  const go = (run: () => Promise<void>) => {
    close();
    void run();
  };
  const runAction = (action: PaletteAction) => {
    if (action.kind === "theme") {
      choose(action.preference);
      close();
      return;
    }
    go(() =>
      action.hash === undefined
        ? navigate({ to: action.to })
        : navigate({ to: action.to, hash: action.hash }),
    );
  };

  return (
    <Command label="Command palette" filter={paletteMatch} loop className="flex flex-col">
      <div className="flex items-center gap-2 border-b border-border px-3">
        <SearchIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <Command.Input
          placeholder="Search pages, projects, connections and notes"
          className="h-11 w-full min-w-0 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
        />
      </div>
      <Command.List className="max-h-[min(60vh,420px)] overflow-x-hidden overflow-y-auto p-1">
        <Command.Empty className="px-2 py-6 text-center text-sm text-muted-foreground">
          Nothing matches. Try a project, a source or a page name.
        </Command.Empty>
        {needs.rows.length === 0 ? null : (
          <Command.Group heading="Needs you" className={GROUP_HEADING}>
            {needs.rows.map((row) => (
              <Command.Item
                key={row.key}
                value={`needs:${row.key}`}
                keywords={[row.title, row.detail, row.project ?? ""]}
                className={ITEM}
                onSelect={() => {
                  go(() => openNeedsYou(navigate, row.link));
                }}
              >
                <Entry text={row.title} detail={row.detail} hint={row.verb} />
              </Command.Item>
            ))}
          </Command.Group>
        )}
        <Command.Group heading="Actions" className={GROUP_HEADING}>
          {PALETTE_ACTIONS.map((action) => (
            <Command.Item
              key={action.label}
              value={`action:${action.label}`}
              keywords={[action.label]}
              className={ITEM}
              onSelect={() => {
                runAction(action);
              }}
            >
              <Entry text={action.label} />
            </Command.Item>
          ))}
        </Command.Group>
        <Command.Group heading="Go to" className={GROUP_HEADING}>
          {GO_TARGETS.map((target) => (
            <Command.Item
              key={target.to}
              value={`go:${target.to}`}
              keywords={[target.label]}
              className={ITEM}
              onSelect={() => {
                go(() => navigate({ to: target.to }));
              }}
            >
              <Entry
                text={target.label}
                hint={
                  <KbdGroup aria-label={`G then ${target.key.toUpperCase()}`}>
                    <Kbd>G</Kbd>
                    <Kbd>{target.key.toUpperCase()}</Kbd>
                  </KbdGroup>
                }
              />
            </Command.Item>
          ))}
          {/* P24.66 (GROWTH-19): each settings page by its name, so "backups" opens Settings > Backups */}
          {SETTINGS_PAGES.map(({ page, label }) => (
            <Command.Item
              key={`settings:${page}`}
              value={`settings:${page}`}
              keywords={[label, "Settings"]}
              className={ITEM}
              onSelect={() => {
                go(() => navigate({ to: `/settings/${page}` }));
              }}
            >
              <Entry text={label} detail="Settings" />
            </Command.Item>
          ))}
        </Command.Group>
        <Command.Group heading="Search" className={GROUP_HEADING}>
          {(projects.data ?? []).map((project) => (
            <Command.Item
              key={`project:${project.project_id}`}
              value={`project:${project.project_id}`}
              keywords={[project.name, ...project.aliases]}
              className={ITEM}
              onSelect={() => {
                go(() =>
                  navigate({
                    to: "/projects/$projectId/overview",
                    params: { projectId: project.project_id },
                  }),
                );
              }}
            >
              <Entry text={project.name} detail="Project" />
            </Command.Item>
          ))}
          {(projects.data ?? []).flatMap((project) =>
            // P24.66 (GROWTH-19): every project tab by its label, so "mem" or "sources mossy" finds it
            PROJECT_TABS.map(({ tab, label }) => (
              <Command.Item
                key={`tab:${project.project_id}:${tab}`}
                value={`tab:${project.project_id}:${tab}`}
                keywords={[label, project.name, ...project.aliases]}
                className={ITEM}
                onSelect={() => {
                  go(() =>
                    navigate({
                      to: `/projects/$projectId/${tab}`,
                      params: { projectId: project.project_id },
                    }),
                  );
                }}
              >
                <Entry text={label} detail={`Project tab · ${project.name}`} />
              </Command.Item>
            )),
          )}
          {(connections.data ?? []).map((connection) => (
            <Command.Item
              key={`connection:${connection.connection_id}`}
              value={`connection:${connection.connection_id}`}
              keywords={[connection.display_name, ...connection.projects.map((p) => p.name)]}
              className={ITEM}
              onSelect={() => {
                go(() =>
                  navigate({
                    to: "/connections/$connectionId",
                    params: { connectionId: connection.connection_id },
                  }),
                );
              }}
            >
              <Entry text={connection.display_name} detail="Connection" />
            </Command.Item>
          ))}
          {notes.map((note) => (
            <Command.Item
              key={`note:${note.projectId}:${note.slug}`}
              value={`note:${note.projectId}:${note.slug}`}
              keywords={[note.title, note.projectName]}
              className={ITEM}
              onSelect={() => {
                go(() =>
                  navigate({
                    to: "/projects/$projectId/memory",
                    params: { projectId: note.projectId },
                    search: { note: note.slug },
                  }),
                );
              }}
            >
              <Entry text={note.title} detail={`Note · ${note.projectName}`} />
            </Command.Item>
          ))}
        </Command.Group>
      </Command.List>
    </Command>
  );
}

function Entry({ text, detail, hint }: { text: string; detail?: string; hint?: ReactNode }) {
  return (
    <>
      <span className="min-w-0 flex-1">
        <span className="block break-words">{text}</span>
        {detail === undefined || detail === "" ? null : (
          <span className="block text-xs break-words text-muted-foreground">{detail}</span>
        )}
      </span>
      {hint === undefined ? null : (
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">{hint}</span>
      )}
    </>
  );
}

type Navigate = ReturnType<typeof useNavigate>;

function openNeedsYou(navigate: Navigate, link: NeedsYouLink): Promise<void> {
  switch (link.to) {
    case "/actions/$proposalId":
      return navigate({ to: link.to, params: { proposalId: link.proposalId } });
    case "/actions":
      return navigate({ to: link.to, search: link.item === undefined ? {} : { item: link.item } });
    case "/connections/$connectionId":
      return navigate({ to: link.to, params: { connectionId: link.connectionId } });
    case "/agents":
      return navigate({ to: link.to, search: { section: link.section } });
    default:
      return navigate({ to: link.to });
  }
}

interface NoteTitle {
  projectId: string;
  projectName: string;
  slug: string;
  title: string;
}

/** The active notes of every project, by title, read only while the palette is open (the Memory tab's query). */
function useNoteTitles(projects: readonly { project_id: string; name: string }[]): NoteTitle[] {
  const client = useApi();
  const reads = useQueries({
    queries: projects.map((project) => ({
      queryKey: memoryQueryKey(project.project_id),
      queryFn: async (): Promise<MemoryOverview> => {
        const { data, error } = await client.GET("/api/projects/{project_id}/memory", {
          params: { path: { project_id: project.project_id } },
        });
        if (data === undefined)
          throw new Error(errorMessage(error, "The project's memory is not available."));
        return data;
      },
    })),
  });
  return projects.flatMap((project, n) =>
    (reads[n]?.data?.notes ?? []).map((note) => ({
      projectId: project.project_id,
      projectName: project.name,
      slug: note.slug,
      title: note.title,
    })),
  );
}
