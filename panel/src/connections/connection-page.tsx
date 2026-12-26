// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import {
  ChevronDownIcon,
  CircleXIcon,
  FolderInputIcon,
  LogInIcon,
  PlugZapIcon,
  RefreshCwIcon,
  SearchIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { type SyntheticEvent, useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import type { ConnectionDetail, DiscoveredPartInfo, StreamInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { useConnection, useProjects, useSettings, useWriteSettings } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { ListPager, ListSearch, NoMatches } from "@/components/list-search";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";
import { AssignDialog } from "@/connections/assign";
import { HistoryImportControls } from "@/connections/history-import";
import { showsHistoryControls } from "@/connections/history-text";
import { SyncEveryControl } from "@/connections/sync-every";
import { errorKindText, fixAction, runStatusText, runTime } from "@/connections/fix";
import {
  type Discovery,
  discoveredSearchTexts,
  discoveredText,
  partText,
  useConnectionTest,
  useDiscovery,
} from "@/connections/checks";
import {
  FailureText,
  HealthBadge,
  KindBadge,
  SyncLine,
  SyncNowButton,
  TestOutcome,
} from "@/connections/parts";
import {
  DEMO_FEED_TEXT,
  DEMO_SETTINGS_TEXT,
  feedHint,
  feedName,
  feedStatus,
  historyText,
  intervalText,
  pullKindText,
  refreshText,
  scheduleOptions,
  scheduleText,
} from "@/connections/feeds";
import { CREDENTIAL_SAVED_LINE, expiryText, useConnectionUpdate } from "@/connections/shared";
import { useSignIn } from "@/connections/sign-in";
import {
  historyLine,
  incrementalActivity,
  newestFeedSync,
  nextRunText,
  nextScheduled,
  noSyncReason,
  signInProvider,
  testBlockedText,
} from "@/connections/state";
import { useSearchPages } from "@/hooks/use-search-pages";
import { credentialLabel } from "@/sources/field-label";
import { ProviderMark } from "@/sources/provider-mark";
import { PROVIDER_MARKS } from "@/sources/provider-marks";
import { isProviderId } from "@/sources/shared";
import { UtcTime } from "@/components/utc-time";
import { ageText, ageTitle } from "@/lib/time";

export function ConnectionPage({ connectionId }: { connectionId: string }) {
  const connection = useConnection(connectionId);
  if (connection.isError) {
    return (
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold">Connection</h1>
        <ErrorState
          title="Couldn't load the connection"
          error={connection.error}
          failedAt={connection.errorUpdatedAt}
          onRetry={() => {
            void connection.refetch();
          }}
        />
        <Link to="/connections" className="underline">
          All connections
        </Link>
      </section>
    );
  }
  if (connection.data === undefined) {
    return <LoadingState label="the connection" shape="detail" />;
  }
  return <ConnectionView detail={connection.data} />;
}

function ConnectionView({ detail }: { detail: ConnectionDetail }) {
  const c = detail.connection;
  const projects = useProjects();
  const discovery = useDiscovery(c.connection_id);
  const tester = useConnectionTest(c.connection_id);
  // `undefined`: closed; `null`: open without a part chosen; a part: opened from its row
  const [assigning, setAssigning] = useState<DiscoveredPartInfo | null | undefined>(undefined);
  const canCheck = detail.connector_available && c.credential_set;
  // P13.31: an OAuth source before sign-in has nothing to test yet; the button says why it is off
  const testBlocked = canCheck && c.needs_sign_in;
  const openAssign = (part: DiscoveredPartInfo | null) => {
    setAssigning(part);
  };
  return (
    <section className="space-y-8">
      {c.needs_sign_in ? <SignInBanner detail={detail} /> : null}
      <header className="space-y-3">
        {/* one header template for every connection page (R-12): title block, then the actions row */}
        <div className="space-y-3">
          <div className="flex items-center gap-3">
            <ConnectionMark source={c.source} />
            <div className="space-y-1">
              <h1 className="text-2xl font-semibold">{c.display_name}</h1>
              <div className="flex flex-wrap items-center gap-2">
                <KindBadge level={c.level} />
                <HealthBadge connection={c} />
                <OpenErrorsChip errors={detail.errors} />
                <SyncLine connection={c} />
              </div>
            </div>
          </div>
          {c.demo ? (
            // P24.82: a demo connection runs on loaded sample data; nothing there syncs, tests or assigns
            <p className="text-sm text-muted-foreground" data-demo-actions="">
              Demo connection: sample data, nothing to sync, test or assign.
            </p>
          ) : (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Connection actions">
              {detail.connector_available ? <SyncNowButton connection={c} /> : null}
              <Button
                variant="outline"
                disabled={!canCheck || testBlocked || tester.busy}
                onClick={() => void tester.run()}
                {...(testBlocked ? { "aria-describedby": "connection-test-blocked" } : {})}
              >
                <PlugZapIcon aria-hidden="true" />
                Test
              </Button>
              <Button
                variant="outline"
                disabled={!canCheck || discovery.busy}
                onClick={() => void discovery.run()}
              >
                <SearchIcon aria-hidden="true" />
                Find apps and campaigns
              </Button>
              {c.level === "account" ? (
                // a project-only connection belongs to its project: nothing to assign (P13.20, V-04)
                // R-02: Assign is the primary only until something is assigned, never before sign-in
                <Button
                  variant={c.needs_sign_in || detail.bindings.length > 0 ? "outline" : "default"}
                  disabled={!canCheck}
                  onClick={() => {
                    openAssign(null);
                  }}
                >
                  <FolderInputIcon aria-hidden="true" />
                  Assign
                </Button>
              ) : null}
            </div>
          )}
        </div>
        <StatusSummary detail={detail} />
        {testBlocked ? (
          <p id="connection-test-blocked" className="text-sm text-muted-foreground">
            {testBlockedText(c.source)}
          </p>
        ) : null}
        {canCheck || c.demo ? null : (
          <p className="text-sm text-muted-foreground">
            {detail.connector_available
              ? "Save a credential to test it, find apps and campaigns, and assign them."
              : "MIA can't sync this source yet, so testing, finding apps and campaigns, and assigning are off."}
          </p>
        )}
        <TestOutcome test={tester.result} />
        {tester.error === null ? null : <ErrorText>{tester.error}</ErrorText>}
      </header>
      <ErrorsSection detail={detail} />
      {/* P24.31: the history import sits with the data feeds, so open sync errors come right under the status */}
      <HistoryImport detail={detail} />
      <StreamsSection detail={detail} key={`feeds-${c.connection_id}`} />
      <RecentRuns detail={detail} />
      <AssignmentsSection
        detail={detail}
        ownerName={
          c.owner_project_id === null
            ? null
            : (projects.data?.find((p) => p.project_id === c.owner_project_id)?.name ?? null)
        }
        discovery={discovery}
        canAssign={canCheck}
        onAssign={openAssign}
      />
      <CredentialSection detail={detail} key={`cred-${c.connection_id}`} />
      {c.writes_available && detail.connector_available ? (
        <WritesSection detail={detail} key={`writes-${c.connection_id}`} />
      ) : null}
      <DangerZone detail={detail} />
      {assigning === undefined ? null : (
        <AssignDialog
          connection={c}
          projects={projects.data ?? []}
          discovery={discovery}
          initialPart={assigning}
          onClose={() => {
            setAssigning(undefined);
          }}
        />
      )}
    </section>
  );
}

/**
 * The status summary under the header (P13.19, V-03): the key, the last and next sync and whether
 * a sync failed, each in words. Queue state only, never a metric (U-01).
 */
function StatusSummary({ detail }: { detail: ConnectionDetail }) {
  const c = detail.connection;
  // P24.85: a built-in source with no next run says why from its Outbound calls row
  const settings = useSettings();
  const offReason =
    settings.data?.outbound.find((row) => row.source === c.source)?.off_reason ?? null;
  // P11.54: "Next sync" is the next scheduled pull's time; a running backfill chunk never replaces it
  const scheduled = nextScheduled(c.sync);
  const next = scheduled === null ? null : nextRunText(scheduled);
  const lane = incrementalActivity(c.sync);
  // P15.06: only open errors count; a resolved one is folded below the open ones
  const failures = detail.errors.filter((e) => e.resolved_at === null).length;
  // P11.54: "Last sync" is the newest successful scheduled or manual pull (the incremental lane);
  // before the lane reports one, the newest the data feed rows show (P13.31)
  const lastSync =
    c.sync.incremental?.last_success_at ?? newestFeedSync(detail.streams) ?? c.last_sync_at;
  const items: { term: string; value: string; title?: string; tone?: string }[] = [
    // P13.31: before an OAuth sign-in the key itself is not the point; "Never expires" misled
    c.needs_sign_in
      ? { term: "Sign-in", value: "Needed" }
      : {
          term: "Key",
          // P24.82: a demo connection has no key and takes none
          value: c.credential_set
            ? expiryText(c.expires_at)
            : c.demo
              ? "Demo data, no key"
              : c.status === "disconnected"
                ? "Deleted when you disconnected"
                : "Not saved yet",
        },
    // P24.31: the last success and the last attempt are two facts; a failed attempt never hides behind
    // a recent success
    // P24.32: a demo connection's rows were loaded, never synced
    {
      term: "Last successful sync",
      value: c.demo ? "Sample data" : ageText(lastSync),
      ...(lastSync === null ? {} : { title: ageTitle(lastSync) }),
    },
    lastAttempt(detail.recent_runs ?? []),
    {
      term: "Next sync",
      value: c.demo
        ? DEMO_FEED_TEXT
        : next !== null
          ? next.text
          : lane === "running"
            ? "Syncing now"
            : lane === "queued"
              ? "Queued"
              : (noSyncReason(c, undefined, offReason) ?? "Not planned yet"),
      ...(c.demo || next?.title === undefined ? {} : { title: next.title }),
    },
  ];
  // nothing syncs before the sign-in, so the card says nothing about sync errors then (P13.31)
  if (!c.needs_sign_in) {
    items.push({
      term: "Sync errors",
      value:
        failures > 0
          ? `${String(failures)} open ${failures === 1 ? "error" : "errors"}`
          : detail.errors.length === 0
            ? "No sync errors"
            : "No open sync errors",
      ...(failures > 0 ? { tone: "text-destructive" } : {}),
    });
  }
  return (
    <dl
      aria-label="Status summary"
      className="grid grid-cols-2 gap-x-6 gap-y-2 rounded-md border border-border p-3 text-sm sm:grid-cols-5"
    >
      {items.map((item) => (
        <div key={item.term} className="space-y-0.5">
          <dt className="text-muted-foreground">{item.term}</dt>
          <dd
            {...(item.title === undefined ? {} : { title: item.title })}
            {...(item.tone === undefined ? {} : { className: item.tone })}
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * P24.56 (INDIE-04, OPS-10): beside "Data available" in the header, a red chip that says how many sync
 * errors are open and links to the Sync errors section; nothing when none is open. Counts only (U-01).
 */
function OpenErrorsChip({ errors }: { errors: ConnectionDetail["errors"] }) {
  const open = errors.filter((e) => e.resolved_at === null).length;
  if (open === 0) return null;
  return (
    <Badge asChild variant="destructive">
      <a href="#sync-errors">
        <CircleXIcon aria-hidden="true" />
        {`${String(open)} open sync ${open === 1 ? "error" : "errors"}`}
      </a>
    </Badge>
  );
}

type RunRow = NonNullable<ConnectionDetail["recent_runs"]>[number];

/**
 * P24.31: "Last attempt" from the newest run (`recent_runs[0]`, newest first), its age and outcome:
 * "12 min ago · Failed"; "None yet" before any run.
 */
function lastAttempt(runs: readonly RunRow[]): { term: string; value: string; title?: string } {
  const run = runs[0];
  const at = run === undefined ? null : (run.finished_at ?? run.started_at);
  if (run === undefined || at === null) return { term: "Last attempt", value: "None yet" };
  return {
    term: "Last attempt",
    value: `${ageText(at)} · ${runStatusText(run.status)}`,
    title: ageTitle(at),
  };
}

/**
 * The history import on its own line (P11.54): "Importing history: 120 of 400 parts (30%)" from the
 * history lane, so backfill progress never moves the status badge; the line is hidden once nothing is
 * left. Next to it, the history import controls (P11.55): pause or resume, and the history depth.
 */
function HistoryImport({ detail }: { detail: ConnectionDetail }) {
  const update = useConnectionUpdate();
  const c = detail.connection;
  const line = historyLine(c.sync);
  // P24.32: a demo connection never imports history, so its controls would do nothing
  const controls = detail.connector_available && !c.demo && showsHistoryControls(c);
  if (line === null && !controls) return null;
  return (
    <section className="space-y-2" aria-label="History import">
      {line === null ? null : (
        <p className="text-sm text-muted-foreground" data-history-import="">
          {line}
        </p>
      )}
      {controls ? <HistoryImportControls connection={c} onSaved={update} /> : null}
    </section>
  );
}

function ConnectionMark({ source }: { source: string }) {
  return isProviderId(source) ? (
    <ProviderMark provider={source} className="size-12" />
  ) : (
    <span
      aria-hidden="true"
      className="inline-flex size-12 shrink-0 items-center justify-center rounded-lg border border-border bg-muted font-semibold text-muted-foreground"
    >
      {source.slice(0, 2).toUpperCase()}
    </span>
  );
}

/** Assignments: the parts bound to projects, and what discovery found with an Assign per free part. */
function AssignmentsSection({
  detail,
  ownerName,
  discovery,
  canAssign,
  onAssign,
}: {
  detail: ConnectionDetail;
  ownerName: string | null;
  discovery: Discovery;
  canAssign: boolean;
  onAssign: (part: DiscoveredPartInfo | null) => void;
}) {
  const found = discovery.parts;
  const source = detail.connection.source;
  const ownerId = detail.connection.owner_project_id;
  const owner = ownerName ?? "its project";
  const waitsForOwner =
    detail.connection.level === "project" &&
    detail.bindings.length === 0 &&
    detail.connection.sync.waiting_for === "binding";
  const pages = useSearchPages(
    found ?? [],
    (part) => discoveredSearchTexts(source, part),
    discovery.runs,
  );
  return (
    <section className="space-y-3" aria-labelledby="connection-assignments">
      <h2 id="connection-assignments" className="text-lg font-semibold">
        Assignments
      </h2>
      {waitsForOwner ? (
        // P24.30: a project-only key whose part is not marked yet never reads "nothing to assign"
        <div className="space-y-2" data-owner-wait="">
          <p className="text-sm">
            Nothing syncs yet: the {sourceName(source)}{" "}
            {detail.connection.sync.waiting_part ?? "part"} this key reads isn&apos;t marked for{" "}
            {owner} yet.
          </p>
          <Button disabled={!canAssign || discovery.busy} onClick={() => void discovery.run()}>
            <SearchIcon aria-hidden="true" />
            Find and add
          </Button>
        </div>
      ) : detail.bindings.length === 0 && detail.connection.level === "project" ? (
        <p className="text-sm" data-owner-project="">
          Belongs to{" "}
          {detail.connection.owner_project_id === null ? (
            "its project"
          ) : (
            <Link
              to="/projects/$projectId/sources"
              params={{ projectId: detail.connection.owner_project_id }}
              className="underline"
            >
              {ownerName ?? "its project"}
            </Link>
          )}
          . Everything this key reads goes to that project, so there is nothing to assign.
        </p>
      ) : detail.bindings.length === 0 && detail.connection.demo ? (
        // P24.82: a demo connection takes no key and no assignment, so it never asks for either
        <p className="text-sm" data-demo-assignments="">
          Not assigned to a project. A demo connection takes no assignments.
        </p>
      ) : detail.bindings.length === 0 ? (
        <EmptyState
          compact
          title="Not assigned to a project yet"
          ask="Ask your agent to assign this connection's accounts and apps to your projects."
          steps={[
            canAssign ? (
              <Button
                key="assign"
                onClick={() => {
                  onAssign(null);
                }}
              >
                Assign to a project
              </Button>
            ) : (
              <span key="save" className="text-sm text-muted-foreground">
                Save a credential first.
              </span>
            ),
          ]}
        >
          Until a part of this connection is in a project, its data goes to no project.
        </EmptyState>
      ) : (
        <Table className="w-full text-left text-sm">
          <TableCaption className="sr-only">
            Accounts and apps of this connection and their projects
          </TableCaption>
          <TableHeader>
            <TableRow className="border-b-2 border-border">
              <TableHead scope="col" className="py-2 whitespace-normal">
                Project
              </TableHead>
              <TableHead className="whitespace-normal" scope="col">
                Account or app
              </TableHead>
              <TableHead className="whitespace-normal" scope="col">
                Added by
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {detail.bindings.map((b) => (
              <TableRow
                key={`${b.project_id}/${b.selector_type}/${b.selector_value}`}
                className="border-b border-border"
              >
                <TableCell className="py-2 whitespace-normal">
                  <Link
                    to="/projects/$projectId"
                    params={{ projectId: b.project_id }}
                    className="underline"
                  >
                    {b.project_name}
                  </Link>
                </TableCell>
                <TableCell className="whitespace-normal">
                  {partText(detail.connection.source, b)}
                </TableCell>
                <TableCell className="whitespace-normal">
                  {b.method === "auto" ? "MIA" : "You"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {discovery.busy ? (
        <p role="status" className="text-sm">
          Looking for accounts and apps…
        </p>
      ) : null}
      {discovery.error === null ? null : <ErrorText>{discovery.error}</ErrorText>}
      {discovery.failure === null ? null : <FailureText error={discovery.failure} />}
      {found === null || discovery.failure !== null ? null : found.length === 0 ? (
        <p className="text-sm text-muted-foreground">This credential sees nothing to assign yet.</p>
      ) : (
        <div className="space-y-2">
          <h3 className="pt-2 text-sm font-medium">Found with this credential</h3>
          <ListSearch query={pages.query} onChange={pages.setQuery} />
          {pages.total === 0 ? (
            <NoMatches query={pages.query} />
          ) : (
            <Table className="w-full text-left text-sm">
              <TableCaption className="sr-only">Found with this credential</TableCaption>
              <TableHeader>
                <TableRow className="border-b-2 border-border">
                  <TableHead scope="col" className="py-2 whitespace-normal">
                    Account or app
                  </TableHead>
                  <TableHead className="whitespace-normal" scope="col">
                    Project
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pages.items.map((part) => (
                  <TableRow
                    key={`${part.selector_type}/${part.selector_value}`}
                    className="border-b border-border"
                  >
                    <TableCell className="py-2 whitespace-normal">
                      {discoveredText(detail.connection.source, part)}
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      {part.project_id !== null ? (
                        (part.project_name ?? part.project_id)
                      ) : waitsForOwner && ownerId !== null ? (
                        <AddToOwner
                          label={`Add ${discoveredText(source, part)} to ${owner}`}
                          owner={owner}
                          onAdd={() => discovery.assign(part, ownerId)}
                        />
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          aria-label={`Assign ${discoveredText(detail.connection.source, part)}`}
                          onClick={() => {
                            onAssign(part);
                          }}
                        >
                          Assign
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          <ListPager pages={pages} label="Pages of what this credential sees" />
        </div>
      )}
    </section>
  );
}

/** A project-only connection's free part goes straight to its owner (P24.30): one click, no dialog. */
function AddToOwner({
  label,
  owner,
  onAdd,
}: {
  label: string;
  owner: string;
  onAdd: () => Promise<string | null>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button
        size="sm"
        variant="outline"
        aria-label={label}
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setError(null);
          void onAdd().then((reason) => {
            setBusy(false);
            setError(reason);
          });
        }}
      >
        Add to {owner}
      </Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </span>
  );
}

function sourceName(source: string): string {
  return isProviderId(source) ? PROVIDER_MARKS[source].name : source;
}

const DEMO_CREDENTIAL_TEXT = "Demo connections run on sample data; no key can be saved.";

/** The credential is never shown (U-08): the page says whether one is saved and offers to replace it. */
function CredentialSection({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const c = detail.connection;
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const missing = detail.credential_fields.filter(
      (f) => f.required && (values[f.name] ?? "").trim() === "",
    );
    if (missing.length > 0) {
      setError(`Enter ${missing.map((f) => f.title).join(", ")}.`);
      return;
    }
    const { data, error: failure } = await client.PUT(
      "/api/connections/{connection_id}/credential",
      { params: { path: { connection_id: c.connection_id } }, body: { values } },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The credential could not be replaced."));
      return;
    }
    setValues({});
    setOpen(false);
    setNotice("The credential was replaced. It will not be shown again.");
    update(data);
  }

  return (
    <section className="space-y-2" aria-labelledby="connection-credential">
      <h2 id="connection-credential" className="text-lg font-semibold">
        Credential
      </h2>
      <p>
        {c.credential_set ? CREDENTIAL_SAVED_LINE : "No credential is saved for this connection."}
      </p>
      {notice === null ? null : (
        <p role="status" className="text-sm">
          {notice}
        </p>
      )}
      {detail.user_oauth && c.credential_set && !c.needs_sign_in ? (
        <SignInSection connectionId={c.connection_id} source={c.source} />
      ) : null}
      {c.demo ? (
        // P24.32: the backend refuses a key for a demo connection (mia/state/demo.py)
        <p className="text-sm text-muted-foreground">{DEMO_CREDENTIAL_TEXT}</p>
      ) : !detail.connector_available ? (
        <p className="text-sm text-muted-foreground">
          MIA can&apos;t sync {c.source} yet; its credential form arrives with that support.
        </p>
      ) : open ? (
        <form
          className="space-y-3 rounded-md border border-border p-4"
          onSubmit={(event) => void submit(event)}
          noValidate
          aria-label="Replace credential"
        >
          {detail.credential_fields.map((f) => (
            <Field
              key={f.name}
              label={credentialLabel(f)}
              {...(f.description === null ? {} : { hint: f.description })}
            >
              {(id, hintId) => (
                <Input
                  id={id}
                  type="password"
                  aria-describedby={hintId}
                  autoComplete="off"
                  spellCheck={false}
                  value={values[f.name] ?? ""}
                  onChange={(event) => {
                    setValues({ ...values, [f.name]: event.target.value });
                  }}
                />
              )}
            </Field>
          ))}
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <div className="flex gap-2">
            <Button type="submit">Save new credential</Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setOpen(false);
                setValues({});
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <Button
          variant="outline"
          onClick={() => {
            setOpen(true);
            setNotice(null);
          }}
        >
          {c.credential_set ? "Change credential" : "Add credential"}
        </Button>
      )}
    </section>
  );
}

/** User-OAuth sources (Google Ads, TikTok Ads): the token comes from a browser sign-in, never from a form. */
export function SignInSection({ connectionId, source }: { connectionId: string; source: string }) {
  const provider = signInProvider(source);
  const { error, start } = useSignIn(connectionId);
  return (
    <div className="space-y-2 rounded-md border border-border p-4">
      <p className="text-sm">
        This source reads with your own OAuth client. Sign in with a {provider} user that can read
        the account. MIA stores the sign-in encrypted and never shows it.
      </p>
      <Button onClick={() => void start()}>Sign in with {provider}</Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

/**
 * The top banner of a connection that waits for its sign-in (P13.25, R-02): what is missing, that
 * nothing syncs until it is done, and the sign-in as the page's one primary action.
 */
function SignInBanner({ detail }: { detail: ConnectionDetail }) {
  const c = detail.connection;
  const provider = signInProvider(c.source);
  const { error, start } = useSignIn(c.connection_id);
  return (
    <div
      role="region"
      aria-label="Finish connecting"
      className="space-y-2 rounded-md border border-warning/40 bg-warning-soft p-4"
      data-sign-in-banner=""
    >
      <p className="text-sm">
        <strong>Finish connecting {c.display_name}.</strong> Sign in with a {provider} account that
        can read this account. MIA syncs nothing until you do.
      </p>
      <Button onClick={() => void start()}>
        <LogInIcon aria-hidden="true" />
        Sign in with {provider}
      </Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

/**
 * "Enable writes" (D-13): reading and writing use separate credentials. The write credential is asked for
 * only here, tested by MIA before it is saved, and never shown again (U-08). An OAuth source signs in a
 * second time for writing instead of a form.
 */
function WritesSection({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const c = detail.connection;
  const provider = signInProvider(c.source);
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const path = { params: { path: { connection_id: c.connection_id } } };

  async function enable(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const missing = detail.credential_fields.filter(
      (f) => f.required && (values[f.name] ?? "").trim() === "",
    );
    if (missing.length > 0) {
      setError(`Enter ${missing.map((f) => f.title).join(", ")}.`);
      return;
    }
    const { data, error: failure } = await client.PUT("/api/connections/{connection_id}/writes", {
      ...path,
      body: { values },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "Writes could not be enabled."));
      return;
    }
    setValues({});
    setOpen(false);
    setNotice("Writes are enabled. The write credential will not be shown again.");
    update(data);
  }

  async function disable() {
    setError(null);
    setNotice(null);
    const { data, error: failure } = await client.DELETE(
      "/api/connections/{connection_id}/writes",
      path,
    );
    if (data === undefined) {
      setError(errorMessage(failure, "Writes could not be disabled."));
      return;
    }
    setNotice("Writes are disabled. The write credential was deleted.");
    update(data);
  }

  async function signIn() {
    setError(null);
    const { data, error: failure } = await client.POST(
      "/api/connections/{connection_id}/oauth/start",
      {
        ...path,
        body: { redirect_uri: `${window.location.origin}/oauth/callback`, purpose: "write" },
      },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The sign-in could not start."));
      return;
    }
    window.location.assign(data.authorization_url);
  }

  const readsWork = c.credential_set && !c.needs_sign_in;
  return (
    <section className="space-y-2" aria-labelledby="connection-writes">
      <h2 id="connection-writes" className="text-lg font-semibold">
        Ad changes (optional)
      </h2>
      <p>
        {c.writes_enabled
          ? `Your agent can suggest changes to this account. A second ${detail.user_oauth ? "sign-in" : "key"} with edit access is saved apart from the read one, and every change still waits for your approval in Approvals.`
          : detail.user_oauth
            ? `MIA only reads this account. To let your agent suggest changes for you to approve, connect a second ${provider} sign-in with edit access. It's stored separately and never shown.`
            : "MIA only reads this account. To let your agent suggest changes for you to approve, add a second key with edit access. MIA tests it first, stores it separately and never shows it."}
      </p>
      <MasterSwitchNote />
      {notice === null ? null : (
        <p role="status" className="text-sm">
          {notice}
        </p>
      )}
      {c.writes_enabled ? (
        <DisableWrites onConfirm={() => void disable()} />
      ) : detail.user_oauth ? (
        readsWork ? (
          <Button variant="outline" onClick={() => void signIn()}>
            Sign in with {provider} for ad changes
          </Button>
        ) : (
          <p className="text-sm text-muted-foreground">
            Finish the read sign-in first. Ad changes use a second sign-in after that.
          </p>
        )
      ) : open ? (
        <form
          className="space-y-3 rounded-md border border-border p-4"
          onSubmit={(event) => void enable(event)}
          noValidate
          aria-label="Enable writes"
        >
          <p className="text-sm">
            Enter a token or key with the write role (for example Meta ads_management or the Apple
            Ads API Read &amp; Write role). MIA tests it before saving it.
          </p>
          {detail.credential_fields
            .filter(
              (f) =>
                detail.user_oauth ||
                !["client_id", "client_secret", "refresh_token"].includes(f.name),
            )
            .map((f) => (
              <Field
                key={f.name}
                label={`Write: ${credentialLabel(f)}`}
                {...(f.description === null ? {} : { hint: f.description })}
              >
                {(id, hintId) =>
                  f.multiline ? (
                    <Textarea
                      id={id}
                      rows={4}
                      aria-describedby={hintId}
                      autoComplete="off"
                      spellCheck={false}
                      value={values[f.name] ?? ""}
                      onChange={(event) => {
                        setValues({ ...values, [f.name]: event.target.value });
                      }}
                    />
                  ) : (
                    <Input
                      id={id}
                      type="password"
                      aria-describedby={hintId}
                      autoComplete="off"
                      spellCheck={false}
                      value={values[f.name] ?? ""}
                      onChange={(event) => {
                        setValues({ ...values, [f.name]: event.target.value });
                      }}
                    />
                  )
                }
              </Field>
            ))}
          <div className="flex gap-2">
            <Button type="submit">Test and enable writes</Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setOpen(false);
                setValues({});
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <Button
          variant="outline"
          onClick={() => {
            setOpen(true);
            setNotice(null);
          }}
        >
          Enable writes
        </Button>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

/**
 * While the Guardrails master switch is off, the Ad changes section says so (R-09): a saved edit sign-in
 * changes nothing until ad account changes are turned on there.
 */
function MasterSwitchNote() {
  const settings = useWriteSettings();
  if (settings.data === undefined || settings.data.master_switch) return null;
  return (
    <p className="text-sm text-muted-foreground" data-master-switch-note="">
      Ad account changes are off in{" "}
      <Link to="/actions/guardrails" className="font-medium text-foreground underline">
        Guardrails
      </Link>
      , so nothing can be changed until you turn them on there.
    </p>
  );
}

/** "Disable writes" deletes the write credential: a confirm names the consequence first (C-04). */
function DisableWrites({ onConfirm }: { onConfirm: () => void }) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button variant="outline">Disable writes</Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Disable writes?</AlertDialogTitle>
          <AlertDialogDescription>
            MIA deletes the write credential. Approved changes not sent yet will fail, and you will
            need to enter a write key again to enable writes.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onConfirm}>
            Disable writes
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/**
 * Data feeds as one compact table (P13.19, V-03): human name, an on/off switch, status, last sync and
 * schedule. The schedules and each feed's history settings sit behind "Edit schedules" with one Save.
 */
function StreamsSection({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const c = detail.connection;

  async function change(stream: string, body: { enabled?: boolean; every?: string | null }) {
    const { data, error: failure } = await client.PATCH(
      "/api/connections/{connection_id}/streams/{stream}",
      { params: { path: { connection_id: c.connection_id, stream } }, body },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "Couldn't change the data feed. Try again."));
      return false;
    }
    update(data);
    return true;
  }

  return (
    <section className="space-y-3" aria-labelledby="connection-streams">
      <h2 id="connection-streams" className="text-lg font-semibold">
        Data feeds
      </h2>
      <p className="text-sm text-muted-foreground">
        What MIA pulls from {c.display_name} and how often.
      </p>
      {c.demo ? (
        <p id="connection-demo-feeds" className="text-sm text-muted-foreground">
          {DEMO_SETTINGS_TEXT}
        </p>
      ) : detail.connector_available ? (
        <SyncEveryControl connectionId={c.connection_id} value={c.sync_every} onSaved={update} />
      ) : null}
      {detail.streams.length === 0 ? (
        <p className="text-muted-foreground">
          {detail.connector_available
            ? "This source has no data feed."
            : "No data feed yet: MIA can't sync this source yet."}
        </p>
      ) : (
        <>
          <div className="overflow-x-auto rounded-md border border-border">
            <Table aria-label="Data feeds">
              <TableHeader className="bg-muted/50">
                <TableRow>
                  {["Data", "Syncs", "Status", "Last sync", "Schedule"].map((name) => (
                    <TableHead key={name} scope="col" className="px-3">
                      {name}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {detail.streams.map((s) => (
                  <TableRow key={s.name}>
                    <TableCell className="px-3 font-medium">{feedName(s.name)}</TableCell>
                    <TableCell className="px-3">
                      <Switch
                        checked={s.enabled}
                        aria-label={`Sync ${feedName(s.name)}`}
                        disabled={c.demo}
                        {...(c.demo ? { "aria-describedby": "connection-demo-feeds" } : {})}
                        onCheckedChange={(checked) => {
                          setError(null);
                          void change(s.name, { enabled: checked });
                        }}
                      />
                    </TableCell>
                    <TableCell className="px-3 break-words whitespace-normal" data-feed-status="">
                      {feedStatus(
                        s,
                        detail.connection,
                        detail.connection.sync.history?.streams?.[s.name],
                        detail.errors.filter((e) => e.stream === s.name),
                      )}
                      <FeedHint hint={feedHint(s)} />
                      <RetryFailedParts
                        connectionId={c.connection_id}
                        stream={s.name}
                        failed={detail.connection.sync.history?.streams?.[s.name]?.failed ?? 0}
                      />
                    </TableCell>
                    {c.demo ? (
                      <TableCell className="px-3">—</TableCell>
                    ) : (
                      <TableCell
                        className="px-3"
                        {...(s.last_success_at === null
                          ? {}
                          : { title: ageTitle(s.last_success_at) })}
                      >
                        {ageText(s.last_success_at)}
                      </TableCell>
                    )}
                    <TableCell className="px-3" data-feed-interval="">
                      {s.not_scheduled == null ? <FeedInterval stream={s} /> : "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {c.demo ? null : (
            <Collapsible open={editing} onOpenChange={setEditing}>
              <CollapsibleTrigger asChild>
                <Button variant="outline">
                  <ChevronDownIcon
                    aria-hidden="true"
                    className={editing ? "rotate-180 transition-transform" : "transition-transform"}
                  />
                  Edit schedules
                </Button>
              </CollapsibleTrigger>
              <CollapsibleContent>
                {editing ? (
                  <ScheduleForm
                    streams={detail.streams}
                    onSave={async (changes) => {
                      setError(null);
                      for (const [stream, every] of changes) {
                        if (!(await change(stream, { every }))) return;
                      }
                      setEditing(false);
                    }}
                    onCancel={() => {
                      setError(null);
                      setEditing(false);
                    }}
                  />
                ) : null}
              </CollapsibleContent>
            </Collapsible>
          )}
        </>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

/**
 * A feed's effective schedule and, under it, why (P11.57): Sync every, its floor, its own, publication.
 * A feed MIA never schedules (`not_scheduled`) shows "—" instead (P24.57).
 */
function FeedInterval({ stream }: { stream: StreamInfo }) {
  const { schedule, reason } = intervalText(stream);
  return (
    <>
      <span className="block">{schedule}</span>
      <span className="block text-sm text-muted-foreground">{reason}</span>
    </>
  );
}

const FOLLOW = "";

/**
 * Every feed's schedule as one select and its history settings in words (zero-day lines hidden), saved
 * together with one Save. The default follows the connection's "Sync every"; a feed's own schedule is
 * never shorter than its freshness floor (ADR-0038).
 */
function ScheduleForm({
  streams,
  onSave,
  onCancel,
}: {
  streams: StreamInfo[];
  onSave: (changes: [string, string | null][]) => Promise<void>;
  onCancel: () => void;
}) {
  // "" follows "Sync every" (no override); any other value is the feed's own schedule (ADR-0038)
  const initial = (s: StreamInfo) => (s.overridden ? s.every : FOLLOW);
  const [chosen, setChosen] = useState<Record<string, string>>(() =>
    Object.fromEntries(streams.map((s) => [s.name, initial(s)])),
  );
  const [busy, setBusy] = useState(false);
  return (
    <form
      aria-label="Feed schedules"
      className="mt-3 space-y-4 rounded-md border border-border p-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        const changes: [string, string | null][] = streams
          .filter((s) => chosen[s.name] !== undefined && chosen[s.name] !== initial(s))
          .map((s) => {
            const every = chosen[s.name] ?? FOLLOW;
            return [s.name, every === FOLLOW ? null : every];
          });
        setBusy(true);
        void onSave(changes).finally(() => {
          setBusy(false);
        });
      }}
    >
      <ul className="space-y-4">
        {streams.map((s) => {
          const lines = [historyText(s), refreshText(s)].filter((l): l is string => l !== null);
          const b = s.backfill;
          return (
            <li key={s.name} className="space-y-1">
              <Field label={`Schedule of ${feedName(s.name)}`}>
                {(id) => (
                  <NativeSelect
                    id={id}
                    value={chosen[s.name] ?? initial(s)}
                    onChange={(event) => {
                      setChosen({ ...chosen, [s.name]: event.target.value });
                    }}
                  >
                    <NativeSelectOption value={FOLLOW}>
                      Follow Sync every (default)
                    </NativeSelectOption>
                    {scheduleOptions(s).map((every) => (
                      <NativeSelectOption key={every} value={every}>
                        {scheduleText(every)}
                      </NativeSelectOption>
                    ))}
                  </NativeSelect>
                )}
              </Field>
              {lines.map((line) => (
                <p key={line} className="text-sm text-muted-foreground">
                  {line}
                </p>
              ))}
              {b.total === 0 ? null : (
                <p className="text-sm text-muted-foreground">
                  <progress
                    className="mr-2 align-middle"
                    max={b.total}
                    value={b.done}
                    aria-label={`History import of ${feedName(s.name)}`}
                  />
                  {`History import: ${String(b.done)} of ${String(b.total)} parts done`}
                  {b.failed > 0 ? `, ${String(b.failed)} failed` : ""}
                </p>
              )}
            </li>
          );
        })}
      </ul>
      <div className="flex gap-2">
        <Button type="submit" disabled={busy}>
          Save
        </Button>
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/**
 * Sync errors at the top of the page (P13.19, V-03), only when a pull failed: what failed, when, the
 * source's words and what to do. A rejected key points at the credential; anything else can retry.
 * P15.06: only open errors are in the red section; resolved ones (the API's resolved_at) fold below it
 * in a neutral, closed section with a Resolved badge and the time they were resolved.
 */
function ErrorsSection({ detail }: { detail: ConnectionDetail }) {
  const c = detail.connection;
  const open = detail.errors.filter((e) => e.resolved_at === null);
  const resolved = detail.errors.filter((e) => e.resolved_at !== null);
  if (open.length === 0 && resolved.length === 0) return null;
  return (
    <>
      {open.length === 0 ? null : (
        <section
          id="sync-errors"
          className="space-y-3 rounded-md border border-destructive p-4"
          aria-labelledby="connection-errors"
        >
          <h2 id="connection-errors" className="flex items-center gap-2 text-lg font-semibold">
            <TriangleAlertIcon aria-hidden="true" className="size-5 text-destructive" />
            Sync errors
          </h2>
          <p className="text-sm">
            {c.status === "auth_error"
              ? `${c.display_name} rejected the saved key, so MIA stopped syncing it. Replace the key below; MIA then fills in the days it missed.`
              : "MIA retries a failed sync on its own. Use Sync now to try again at once."}
          </p>
          <FixIt detail={detail} errorKind={open[0]?.error_kind ?? null} />
          <ul className="space-y-2 text-sm" aria-label="Sync errors">
            {open.map((e, index) => (
              <li
                key={`${e.stream}/${String(index)}`}
                className="rounded-md border border-border p-3"
              >
                <ErrorLine error={e} />
                <p className="font-mono break-words">{e.error}</p>
              </li>
            ))}
          </ul>
          {/* P24.31 (OPS-18): one click to the server's error lines */}
          <p className="text-sm">
            <Link to="/settings/logs" search={{ level: "ERROR" }} className="underline">
              Server logs (errors)
            </Link>
          </p>
        </section>
      )}
      {resolved.length === 0 ? null : <ResolvedErrors errors={resolved} />}
    </>
  );
}

/**
 * P24.05 (mockup 05b): the cause in words, when data last arrived and exactly one fix for the error kind
 * of the newest open error (`fixAction`).
 */
function FixIt({ detail, errorKind }: { detail: ConnectionDetail; errorKind: string | null }) {
  const c = detail.connection;
  const fix = fixAction(errorKind, c.status);
  const lastSync =
    c.sync.incremental?.last_success_at ?? newestFeedSync(detail.streams) ?? c.last_sync_at;
  // P24.31: since when it is broken, from the oldest open error
  const since = oldestOpenFailure(detail.errors);
  return (
    <div role="group" aria-label="Fix it" className="space-y-2 rounded-md bg-muted p-3 text-sm">
      <p>
        <strong>{fix.cause}</strong>
        {since === null ? null : (
          <>
            {" "}
            Open since <UtcTime value={since} />.
          </>
        )}{" "}
        {lastSync === null ? (
          "No sync has succeeded yet."
        ) : (
          <>
            Last successful sync <UtcTime value={lastSync} />.
          </>
        )}
      </p>
      {fix.kind === "sync" ? (
        <SyncNowButton connection={c} label={fix.label} />
      ) : fix.href.startsWith("#") ? (
        <Button variant="outline" asChild>
          <a href={fix.href}>{fix.label}</a>
        </Button>
      ) : (
        <Button variant="outline" asChild>
          <Link to={fix.href}>{fix.label}</Link>
        </Button>
      )}
    </div>
  );
}

/** P24.31: the failure time of the oldest open sync error, or `null` when none says when. */
function oldestOpenFailure(errors: readonly SyncError[]): string | null {
  let oldest: string | null = null;
  for (const e of errors) {
    if (e.resolved_at !== null || e.failed_at === null) continue;
    if (oldest === null || Date.parse(e.failed_at) < Date.parse(oldest)) oldest = e.failed_at;
  }
  return oldest;
}

/**
 * P24.05: the connection's last runs (`recent_runs`, the same list `connection_get` serves): when, which
 * feed, which kind of pull, the outcome, the rows the run's pull recorded as the source returned them
 * (P24.18; "—" when unknown, nothing computed, U-01) and a failed run's error kind and source text.
 */
function RecentRuns({ detail }: { detail: ConnectionDetail }) {
  const runs = detail.recent_runs ?? [];
  return (
    <section className="space-y-3" aria-labelledby="connection-runs">
      <h2 id="connection-runs" className="text-lg font-semibold">
        Recent runs
      </h2>
      {runs.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No runs yet. The first sync shows up here when it starts.
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Finished</TableHead>
              <TableHead>Data feed</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Result</TableHead>
              <TableHead className="text-right">Rows</TableHead>
              <TableHead>Note</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {runs.map((r, index) => {
              const at = r.finished_at ?? r.started_at;
              const kindText = errorKindText(r.error_kind);
              return (
                <TableRow key={`${r.stream}/${String(index)}`}>
                  <TableCell className="font-mono whitespace-nowrap">
                    {at === null ? "—" : runTime(at)}
                  </TableCell>
                  <TableCell>{feedName(r.stream)}</TableCell>
                  <TableCell>
                    {pullKindText(r.kind)}
                    {r.window_start === null
                      ? null
                      : ` · ${r.window_start} to ${r.window_end ?? "…"}`}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        r.status === "failed"
                          ? "destructive"
                          : r.status === "done"
                            ? "success"
                            : "muted"
                      }
                    >
                      {runStatusText(r.status)}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono tabular-nums">
                    {r.rows === null ? "—" : r.rows.toLocaleString("en-US")}
                  </TableCell>
                  <TableCell className="text-sm break-words">
                    {kindText === null ? null : <span className="font-medium">{kindText}</span>}
                    {r.error === null ? null : (
                      <span className="block font-mono text-muted-foreground">{r.error}</span>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </section>
  );
}

type SyncError = ConnectionDetail["errors"][number];

/** What failed and when: the feed, the kind of pull, its window and the failure time. */
function ErrorLine({ error: e }: { error: SyncError }) {
  return (
    <p className="font-medium">
      {feedName(e.stream)} · {pullKindText(e.kind)}
      {e.window_start === null ? "" : ` · ${e.window_start} to ${e.window_end ?? "…"}`}
      {e.failed_at === null ? null : (
        <>
          {" · "}
          <UtcTime value={e.failed_at} />
        </>
      )}
    </p>
  );
}

/** P15.06: errors a later success or a passed test resolved, folded and closed by default. */
function ResolvedErrors({ errors }: { errors: SyncError[] }) {
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="rounded-md border border-border">
      <CollapsibleTrigger asChild>
        <button
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm font-medium focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        >
          <ChevronDownIcon
            aria-hidden="true"
            className={
              open ? "size-4 transition-transform" : "size-4 -rotate-90 transition-transform"
            }
          />
          Resolved sync errors ({String(errors.length)})
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent className="border-t border-border px-3 py-2">
        <ul className="space-y-2 text-sm text-muted-foreground" aria-label="Resolved sync errors">
          {errors.map((e, index) => (
            <li
              key={`${e.stream}/${String(index)}`}
              className="rounded-md border border-border p-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <ErrorLine error={e} />
                <Badge variant="muted">Resolved</Badge>
                {e.resolved_at === null ? null : (
                  <span>
                    resolved <UtcTime value={e.resolved_at} />
                  </span>
                )}
              </div>
              <p className="font-mono break-words">{e.error}</p>
            </li>
          ))}
        </ul>
      </CollapsibleContent>
    </Collapsible>
  );
}

/**
 * "Disconnect" (P13.19, V-08) in a danger-zone card: the confirm names the source and the projects it
 * is in. MIA stops syncing and deletes the saved keys; data already synced stays (U-04).
 */
function DangerZone({ detail }: { detail: ConnectionDetail }) {
  const client = useApi();
  const update = useConnectionUpdate();
  const c = detail.connection;
  const [error, setError] = useState<string | null>(null);
  const connected = c.credential_set || c.writes_enabled;
  const projectNames = c.projects.map((p) => p.name);

  async function disconnect() {
    setError(null);
    const { data, error: failure } = await client.DELETE("/api/connections/{connection_id}", {
      params: { path: { connection_id: c.connection_id } },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The connection could not be disconnected."));
      return;
    }
    update(data);
  }

  return (
    <section
      className="space-y-3 rounded-md border border-destructive/60 p-4"
      aria-labelledby="connection-danger"
    >
      <h2 id="connection-danger" className="text-lg font-semibold">
        Danger zone
      </h2>
      {connected ? (
        <>
          <p className="text-sm">
            Disconnect {c.display_name}: MIA stops syncing it and deletes the saved key. Data
            already synced stays.
          </p>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button variant="destructive">Disconnect</Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Disconnect {c.display_name}?</AlertDialogTitle>
                <AlertDialogDescription>
                  MIA stops syncing {c.display_name} and deletes its saved key
                  {c.writes_enabled ? " and its write key" : ""}. Data already synced stays
                  {projectNames.length === 0 ? "." : ` in ${joinNames(projectNames)}.`} To connect
                  it again, save a new key on this page.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={() => void disconnect()}>
                  Disconnect
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {c.status === "disconnected"
            ? "Disconnected: MIA doesn't sync this source. Data already synced stays. Save a new key above to connect it again."
            : "Nothing to disconnect: no key is saved."}
        </p>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

/** "Run Club", "Run Club and Snap Notes", "A, B and C". */
function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1] ?? ""}`;
}

/** How to fix a held feed (P11.39), under its state; source text is rendered as text only (S-08). */
/**
 * "Retry failed parts" (P11.44): next to "History import: N parts failed", queues exactly that feed's failed
 * history parts again (`POST /api/connections/{id}/streams/{stream}/retry-history`).
 */
function RetryFailedParts({
  connectionId,
  stream,
  failed,
}: {
  connectionId: string;
  stream: string;
  failed: number;
}) {
  const client = useApi();
  const update = useConnectionUpdate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (failed <= 0) return null;
  const run = async () => {
    setBusy(true);
    setError(null);
    const { data, error: refused } = await client.POST(
      "/api/connections/{connection_id}/streams/{stream}/retry-history",
      { params: { path: { connection_id: connectionId, stream } } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(refused, "The failed parts could not be queued again."));
      return;
    }
    update(data);
  };
  return (
    <span className="mt-1 flex flex-col gap-1">
      <Button
        variant="outline"
        size="sm"
        className="w-fit"
        disabled={busy}
        onClick={() => void run()}
        aria-label={`Retry failed parts: ${feedName(stream)}`}
      >
        <RefreshCwIcon aria-hidden="true" />
        Retry failed parts
      </Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </span>
  );
}

function FeedHint({ hint }: { hint: string | null }) {
  if (hint === null) return null;
  return (
    <span className="block text-xs text-muted-foreground" data-feed-hint="">
      {hint}
    </span>
  );
}
