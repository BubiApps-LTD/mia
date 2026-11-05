// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { CircleCheckIcon, InboxIcon } from "lucide-react";
import { type SyntheticEvent, useId, useState } from "react";

import type { UnassignedItem, UnassignedList } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { PROJECTS_QUERY_KEY, UNASSIGNED_QUERY_KEY, useUnassigned } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { ErrorText } from "@/components/form";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { unassignedCount } from "@/connections/state";
import { SELECT_CLASS } from "@/projects/shared";
import { LocalTime } from "@/components/local-time";

type Project = UnassignedList["projects"][number];

const SECTIONS = [
  {
    key: "campaigns",
    title: "Campaigns",
    empty: "Every campaign belongs to a project.",
  },
  {
    key: "store_apps",
    title: "Store apps",
    empty: "Every store app belongs to a project.",
  },
  {
    key: "ad_units",
    title: "Ad units",
    empty: "Every ad unit belongs to a project.",
  },
] as const;

function itemLabel(item: UnassignedItem): string {
  if (item.kind === "campaign") return item.name ?? `Campaign ${item.value}`;
  if (item.kind === "store_app" && item.name !== null) return `${item.name} (${item.value})`;
  return item.value;
}

function stateText(item: UnassignedItem, projects: Project[]): string {
  if (item.assigned_project_id !== null) {
    const name =
      projects.find((p) => p.project_id === item.assigned_project_id)?.name ??
      item.assigned_project_id;
    return `Assigned to ${name}; it moves there with the next sync.`;
  }
  switch (item.reason) {
    case "candidate": {
      const name =
        projects.find((p) => p.project_id === item.suggested_project_id)?.name ??
        item.suggested_project_id ??
        "a project";
      return `A registered app of ${name} has the store key this store reports; confirm to assign it there.`;
    }
    case "ambiguous":
      return "Its store keys match more than one registered app, so it was not suggested; assign it here.";
    case "conflict":
      return "Assigned to several projects, so its data goes to none of them.";
    case "no_app":
      return "It promotes no app (e.g. web traffic), so it was not assigned automatically.";
    case "unmatched":
      return item.kind === "store_app"
        ? "No registered app has its store key; add the app or assign it here."
        : "The app it promotes is not registered in any project; add the app or assign it here.";
    case "unsupported":
      return "MIA cannot assign this promotion type automatically; assign it here.";
    default:
      return "Not assigned to any project; its data goes to none of them.";
  }
}

/**
 * One unassigned part with its one-click assignment: choose the project (and the connection when the
 * source has several) and assign. The source-reported name is shown as plain text (S-08).
 */
function UnassignedRow({ item, projects }: { item: UnassignedItem; projects: Project[] }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const id = useId();
  const [project, setProject] = useState(
    item.assigned_project_id ?? item.suggested_project_id ?? "",
  );
  const [connection, setConnection] = useState(item.connections[0]?.connection_id ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const label = itemLabel(item);
  const confirming =
    item.reason === "candidate" &&
    item.assigned_project_id === null &&
    project !== "" &&
    project === item.suggested_project_id;

  async function assign(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (project === "") {
      setError("Choose the project it belongs to.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/unassigned/assign", {
      body: { kind: item.kind, connection_id: connection, value: item.value, project_id: project },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "It could not be assigned."));
      return;
    }
    queryClient.setQueryData(UNASSIGNED_QUERY_KEY, data);
    void queryClient.invalidateQueries({ queryKey: PROJECTS_QUERY_KEY });
  }

  return (
    <li className="space-y-2 rounded-md border border-border p-3">
      <div>
        <p className="font-medium">{label}</p>
        <p className="text-sm text-muted-foreground">
          {item.source}
          {item.account_id === null ? null : ` · account ${item.account_id}`}
          {item.kind === "campaign" ? ` · ID ${item.value}` : null}
          {item.status === null ? null : ` · ${item.status}`}
        </p>
        {item.promoted_app_ref === null || item.promoted_app_ref === undefined ? null : (
          <p className="text-sm break-all text-muted-foreground">
            Promoted app as reported: {item.promoted_app_ref}
          </p>
        )}
        <p className="text-sm">{stateText(item, projects)}</p>
      </div>
      {item.connections.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No connection of {item.source} is saved.{" "}
          <Link to="/connections" className="underline">
            Connect it on Connections
          </Link>
        </p>
      ) : (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => void assign(e)}>
          <div className="space-y-1">
            <label htmlFor={`${id}-project`} className="block text-sm font-medium">
              Project
            </label>
            <select
              id={`${id}-project`}
              aria-label={`Project for ${label}`}
              className={SELECT_CLASS}
              value={project}
              onChange={(e) => {
                setProject(e.target.value);
              }}
            >
              <option value="">Choose a project</option>
              {projects.map((p) => (
                <option key={p.project_id} value={p.project_id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          {item.connections.length > 1 ? (
            <div className="space-y-1">
              <label htmlFor={`${id}-connection`} className="block text-sm font-medium">
                Through connection
              </label>
              <select
                id={`${id}-connection`}
                className={SELECT_CLASS}
                value={connection}
                onChange={(e) => {
                  setConnection(e.target.value);
                }}
              >
                {item.connections.map((c) => (
                  <option key={c.connection_id} value={c.connection_id}>
                    {c.display_name}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          <Button
            type="submit"
            disabled={busy}
            aria-label={`${confirming ? "Confirm" : "Assign"} ${label}`}
          >
            {confirming ? "Confirm" : "Assign"}
          </Button>
        </form>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

/** The page's empty state: what is (not) there, and the way to Connections. */
function UnassignedEmpty({
  icon,
  title,
  text,
}: {
  icon: "inbox" | "done";
  title: string;
  text: string;
}) {
  const Icon = icon === "inbox" ? InboxIcon : CircleCheckIcon;
  return (
    <Empty className="border border-dashed border-border">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        <EmptyDescription>{text}</EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button asChild variant="outline">
          <Link to="/connections">Go to connections</Link>
        </Button>
      </EmptyContent>
    </Empty>
  );
}

/**
 * The Unassigned page: campaigns, store apps and ad units the sources report that belong to no project.
 * Their data mixes into no project (U-09) until they are assigned here.
 */
export function UnassignedPage() {
  const unassigned = useUnassigned();
  const data = unassigned.data;
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold">Needs project assignment</h1>
      <p className="text-muted-foreground">
        Campaigns, apps and ad units MIA found that aren&apos;t in a project yet. Assign them and
        their full history moves over on the next sync.
      </p>
      <QueryFallback query={unassigned} label="items without a project" />
      {data === undefined ? null : data.generation === null ? (
        <UnassignedEmpty
          icon="inbox"
          title="Nothing to assign"
          text="Campaigns and apps that aren't in a project show up here after a sync."
        />
      ) : unassignedCount(data) === 0 ? (
        <UnassignedEmpty
          icon="done"
          title="Everything is in a project"
          text="Every campaign, app and ad unit the sources report belongs to a project."
        />
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            Published snapshot {data.generation}
            {data.published_at === null ? null : (
              <>
                {" · "}
                <LocalTime value={data.published_at} />
              </>
            )}
            .{data.truncated ? " Only the first items are shown." : null}
          </p>
          {SECTIONS.map((section) => {
            const items = data[section.key];
            return (
              <section key={section.key} className="space-y-3" aria-labelledby={section.key}>
                <h2 id={section.key} className="text-lg font-semibold">
                  {section.title} ({items.length})
                </h2>
                {items.length === 0 ? (
                  <p className="text-muted-foreground">{section.empty}</p>
                ) : (
                  <ul className="space-y-2" aria-label={section.title}>
                    {items.map((item) => (
                      <UnassignedRow
                        key={`${item.kind}/${item.source}/${item.value}`}
                        item={item}
                        projects={data.projects}
                      />
                    ))}
                  </ul>
                )}
              </section>
            );
          })}
        </>
      )}
    </section>
  );
}
