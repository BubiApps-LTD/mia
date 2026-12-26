// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import {
  CircleCheckIcon,
  CircleXIcon,
  InfoIcon,
  type LucideIcon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { type ReactNode, useState } from "react";

import type { DoctorCheck, OutboundSource, SettingsState, SwitchChange } from "@/api/client";
import {
  useMcpTab,
  useSessions,
  useSettings,
  useSetupState,
  useSystemDoctor,
  useWriteSettings,
} from "@/api/queries";
import { UtcTime } from "@/components/utc-time";
import { QueryFallback, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { SystemItemList } from "@/home/system-item-list";
import { systemItems } from "@/home/system-items";
import { describeUserAgent } from "@/lib/user-agent";
import { liveGrant } from "@/mcp/clients";
import { cn } from "@/lib/utils";
import { visibleText } from "@/lib/visible-text";

import { BackupScheduleText } from "./backups-section";
import { keyState } from "./key-state";
import { Section } from "./shared";
import { formatBytes } from "./settings-utils";
import { actorWords, BACKUP_GUIDE_URL } from "./system-text";

// P24.09 (docs/panel/panel.md#system--security, J-22, X-39): one page answers "is this installation
// safe": where the backups go and when the last one ran, whether the encryption key has a copy off the
// server, two-factor sign-in, how many browsers are signed in (the full list is on Password & sign-in), the write master switch with its history, and the
// `mia doctor` report. P24.61: it opens with what to check (Home's list), sums up the access tokens and says
// only what MIA knows about backups, the key copy and ports. It changes nothing a human must decide elsewhere: enrolment and turning writes on
// stay on their own pages (panel-only). The agent reads the same over MCP (`system_doctor`,
// `backups_list`, `settings_get`, `setup_status`, `guardrails_get`).

/** A state's tone: fine, worth knowing, needs the human, broken. Always an icon and a word too. */
export type SystemTone = "ok" | "info" | "warn" | "fail";

const TONE_ICON: Readonly<Record<SystemTone, LucideIcon>> = {
  ok: CircleCheckIcon,
  info: InfoIcon,
  warn: TriangleAlertIcon,
  fail: CircleXIcon,
};

const TONE_CLASS: Readonly<Record<SystemTone, string>> = {
  ok: "text-success",
  info: "text-muted-foreground",
  warn: "text-warning",
  fail: "text-destructive",
};

const CHECK_WORD: Readonly<Record<DoctorCheck["status"], string>> = {
  ok: "OK",
  info: "Info",
  warn: "Warning",
  fail: "Failed",
};

/** One state line: an icon and a word in the tone's colour, then the cause (never colour alone). */
export function SystemState({
  tone,
  word,
  children,
}: {
  tone: SystemTone;
  word: string;
  children?: ReactNode;
}) {
  const Icon = TONE_ICON[tone];
  return (
    <p data-system-state={tone} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      <span className={cn("inline-flex items-center gap-1.5 font-semibold", TONE_CLASS[tone])}>
        <Icon aria-hidden="true" data-icon={tone} className="size-4 shrink-0" />
        <span>{word}</span>
      </span>
      {children === undefined ? null : <span className="text-muted-foreground">{children}</span>}
    </p>
  );
}

function onOff(on: boolean): string {
  return on ? "On" : "Off";
}

/** The System & security page (`/settings/system`). */
export function SettingsSystemPage() {
  const settings = useSettings();
  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        How this installation is protected. Ask your agent to run MIA&apos;s system check: it reads
        the same report.
      </p>
      <QueryState query={settings} label="the settings" shape="detail">
        {(state) => (
          <>
            <ToCheckSummary state={state} />
            <BackupsSummary state={state} />
            <KeySummary state={state} />
            <TwoFactorSummary enabled={state.security.totp_enabled} />
            <OutboundSection sources={state.outbound} />
          </>
        )}
      </QueryState>
      <SessionsSummary />
      <AccessTokensSummary />
      <MasterSwitchSection />
      <DoctorSection />
    </div>
  );
}

// --- what to check -------------------------------------------------------------------------------------

/**
 * The page opens with what needs a check (P24.61, OPS-01): the same list Home's System line names, each item
 * linked to its card below. Until the setup state answers, the key item is unknown, so the fallback shows.
 */
function ToCheckSummary({ state }: { state: SettingsState }) {
  const setup = useSetupState(true);
  // the time the page opened: a backup's age is checked against it, as on Home
  const [now] = useState(() => Date.now());
  if (setup.data === undefined) return <QueryFallback query={setup} label="what to check" />;
  const items = systemItems(state, setup.data, now);
  if (items.length === 0) {
    return (
      <Section title="Nothing to check">
        <SystemState tone="ok" word="All fine">
          Two-factor sign-in, the encryption key copy and the local backups need nothing from you.
        </SystemState>
      </Section>
    );
  }
  return (
    <Section title={`To check: ${String(items.length)}`}>
      <SystemItemList items={items} />
    </Section>
  );
}

// --- backups -------------------------------------------------------------------------------------------

function BackupsSummary({ state }: { state: SettingsState }) {
  const doctor = useSystemDoctor();
  const backups = state.backups;
  const newest = backups.files[0];
  const check = doctor.data?.checks.find((c) => c.name === "backups");
  return (
    <Section title="Backups" id="backups">
      {newest === undefined ? (
        <SystemState tone="info" word="No backup yet">
          <BackupScheduleText backups={backups} />
        </SystemState>
      ) : (
        <SystemState tone={check?.status === "fail" ? "fail" : "ok"} word="Backed up">
          Last backup <UtcTime value={newest.modified_at} /> · {formatBytes(newest.size_bytes)}
        </SystemState>
      )}
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Target</dt>
        <dd className="min-w-0 font-mono break-all">{backups.directory}</dd>
        <dt className="text-muted-foreground">Kept</dt>
        <dd>
          {backups.files.length} of {backups.keep} local backups
        </dd>
      </dl>
      <p className="text-sm">
        They sit on this server&apos;s disk and don&apos;t include the encryption key. Copy both
        elsewhere for full recovery.
      </p>
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <Link to="/settings/backups" className="font-medium underline">
          Backup settings
        </Link>
        <a
          href={BACKUP_GUIDE_URL}
          target="_blank"
          rel="noreferrer"
          className="font-medium underline"
        >
          How to back up and restore
        </a>
      </p>
    </Section>
  );
}

// --- the encryption key --------------------------------------------------------------------------------

function KeySummary({ state }: { state: SettingsState }) {
  const setup = useSetupState(true);
  const doctor = useSystemDoctor();
  const key = state.security.master_key;
  const found = keyState(
    setup.data,
    doctor.data?.checks.find((c) => c.name === "master key"),
  );
  return (
    <Section title="Encryption key" id="encryption-key">
      {found === null ? (
        <QueryFallback query={setup} label="the key backup state" />
      ) : (
        <SystemState tone={found.tone} word={found.word}>
          {"at" in found ? <UtcTime value={found.at} /> : found.cause}
        </SystemState>
      )}
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Key ID</dt>
        <dd className="font-mono break-all">{key.key_id}</dd>
        <dt className="text-muted-foreground">Kept in</dt>
        <dd>
          {key.source === "environment"
            ? "The MIA_MASTER_KEY environment variable"
            : "A key file on this server"}
        </dd>
      </dl>
      <p className="text-sm">MIA never shows the key itself.</p>
      <Link to="/settings/security" className="text-sm font-medium underline">
        Where&apos;s my encryption key?
      </Link>
    </Section>
  );
}

// --- two-factor sign-in --------------------------------------------------------------------------------

function TwoFactorSummary({ enabled }: { enabled: boolean }) {
  return (
    <Section title="Two-factor sign-in" id="two-factor">
      {enabled ? (
        <SystemState tone="ok" word="On">
          Every sign-in asks for a code from your authenticator app.
        </SystemState>
      ) : (
        <SystemState tone="warn" word="Off">
          A stolen password alone opens this panel.
        </SystemState>
      )}
      <Link to="/settings/security" className="text-sm font-medium underline">
        {enabled ? "Manage two-factor sign-in" : "Set up two-factor sign-in"}
      </Link>
    </Section>
  );
}

// --- outbound calls ------------------------------------------------------------------------------------

/** Why an outbound row is off (P24.55), the same reason `settings_get` serves the agent. */
const OFF_TEXT: Record<NonNullable<OutboundSource["off_reason"]>, string> = {
  demo: "Off: demo data; nothing is called",
  not_added: "Off: MIA adds it when its scheduler starts",
  no_active_connection: "Off: no active connection",
  no_source_yet: "Off: starts when you connect your first source",
  switched_off: "Off: turned off in Settings › General",
};

/** The demo's ECB row says what the demo uses instead of the real rates. */
const DEMO_ECB_OFF_TEXT = "Off: the demo uses sample exchange rates; nothing is synced";

/** A host with a break opportunity after each dot (P25.39): a narrow column wraps it between labels
 * ("storage." / "googleapis.com"), never inside one. */
function hostWithBreaks(host: string): ReactNode[] {
  return host
    .split(".")
    .flatMap((label, i, all) => (i < all.length - 1 ? [label + ".", <wbr key={i} />] : [label]));
}

function offText(row: OutboundSource): string {
  const reason = row.off_reason ?? null;
  if (reason === null) return "Off";
  if (reason === "demo" && row.source === "ecb_fx") return DEMO_ECB_OFF_TEXT;
  return OFF_TEXT[reason];
}

/** The U-05 allowlist per source (P24.41): the hosts MIA may call (each `*.` host with its reason from the
 * connector spec, P24.62), the newest finished pull and the connections whose newest pull was blocked for
 * a host not allowed. MIA records jobs, not single requests,
 * so there is no call log here. The egress fix of a connection links to this section (`#outbound`). */
function OutboundSection({ sources }: { sources: OutboundSource[] }) {
  return (
    <Section title="Outbound calls" id="outbound">
      <p className="text-sm">
        MIA calls only these hosts; a host starting with * is any address under that domain, for the
        reason shown. Every call goes through the source&apos;s allowlist; a call to any other host
        is blocked.
      </p>
      <Table aria-label="Allowed hosts per source">
        <TableHeader>
          <TableRow>
            <TableHead>Source</TableHead>
            <TableHead>Allowed hosts</TableHead>
            <TableHead>Last sync finished</TableHead>
            <TableHead>Blocked calls</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {sources.map((row) => (
            <TableRow key={row.source} data-outbound={row.source}>
              <TableCell className="whitespace-normal">
                {row.display_name}
                {row.on ? null : <span className="text-muted-foreground"> · {offText(row)}</span>}
              </TableCell>
              <TableCell className="whitespace-normal">
                <ul className="space-y-0.5">
                  {row.hosts.map((host) => {
                    const reason = row.host_reasons[host];
                    return (
                      <li key={host}>
                        <span className="font-mono break-words">{hostWithBreaks(host)}</span>
                        {reason ? (
                          <span data-host-reason className="block text-xs text-muted-foreground">
                            {reason}
                          </span>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              </TableCell>
              <TableCell>
                {row.last_pull_finished_at === null ? (
                  <span className="text-muted-foreground">None yet</span>
                ) : (
                  <UtcTime value={row.last_pull_finished_at} />
                )}
              </TableCell>
              <TableCell className="whitespace-normal">
                {row.refused.length === 0 ? (
                  <span className="text-muted-foreground">None</span>
                ) : (
                  <ul className="space-y-1">
                    {row.refused.map((refusal) => (
                      <li key={refusal.connection_id}>
                        <SystemState tone="warn" word="Host not allowed">
                          <Link
                            to="/connections/$connectionId"
                            params={{ connectionId: refusal.connection_id }}
                            className="font-medium underline"
                          >
                            Blocked <UtcTime value={refusal.at} />
                          </Link>
                        </SystemState>
                      </li>
                    ))}
                  </ul>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

// --- sessions ------------------------------------------------------------------------------------------

/** How many browsers are signed in (P24.38); the one full list, with sign-out, is on Password & sign-in. */
function SessionsSummary() {
  const sessions = useSessions();
  const list = sessions.data;
  const current = list?.find((s) => s.current);
  let summary: string | null = null;
  if (list !== undefined) {
    summary =
      list.length === 1 && current !== undefined
        ? `1 signed-in browser: ${describeUserAgent(current.user_agent)} (this browser)`
        : `${String(list.length)} signed-in browser${list.length === 1 ? "" : "s"}`;
  }
  return (
    <Section title="Sessions">
      {summary === null ? (
        <QueryFallback query={sessions} label="sessions" />
      ) : (
        <p className="text-sm">{summary}</p>
      )}
      <Link to="/settings/security" className="text-sm font-medium underline">
        Manage sessions
      </Link>
    </Section>
  );
}

// --- access tokens -------------------------------------------------------------------------------------

/**
 * Who holds access (P24.61, OPS-05): the owner's active access tokens, how many never expire, the newest
 * agent call and whether the local agent is allowed; the list itself is on Agents & access. A pending or
 * failed read shows the fallback, never a zero.
 */
function AccessTokensSummary() {
  const tab = useMcpTab();
  const data = tab.data;
  return (
    <Section title="Access tokens">
      {data === undefined ? (
        <QueryFallback query={tab} label="the access tokens" />
      ) : (
        <AccessTokensState tab={data} />
      )}
      <Link to="/agents" search={{ section: "tokens" }} className="text-sm font-medium underline">
        Manage access tokens
      </Link>
    </Section>
  );
}

function AccessTokensState({ tab }: { tab: NonNullable<ReturnType<typeof useMcpTab>["data"]> }) {
  const active = tab.tokens.filter((t) => t.active && t.revoked_at === null);
  const own = active.filter((t) => t.kind === "token");
  const never = own.filter((t) => t.expires_at === null).length;
  const calls = active
    .map((t) => t.last_call_at ?? null)
    .filter((at): at is string => at !== null)
    .sort();
  const newest = calls.at(-1);
  const count =
    own.length === 0
      ? "No access tokens"
      : `${String(own.length)} access token${own.length === 1 ? "" : "s"}`;
  return (
    <>
      <p className="text-sm">{count}</p>
      {never === 0 ? null : (
        <SystemState tone="warn" word={`${String(never)} never expire${never === 1 ? "s" : ""}`}>
          A token without an end date works until you revoke it.
        </SystemState>
      )}
      <p className="text-sm">
        {newest === undefined ? (
          "No calls yet"
        ) : (
          <>
            Last call <UtcTime value={newest} />
          </>
        )}
      </p>
      <p className="text-sm">
        Local agent: {liveGrant(tab) === undefined ? "not allowed" : "allowed"}
      </p>
    </>
  );
}

// --- the write master switch ---------------------------------------------------------------------------

function MasterSwitchSection() {
  const writes = useWriteSettings();
  return (
    <Section title="Allow ad account changes">
      <QueryState query={writes} label="the write settings" shape="detail">
        {(data) => (
          <div className="space-y-3">
            {data.master_switch ? (
              <SystemState tone="warn" word="On">
                Ad-account changes you approve can be applied.
              </SystemState>
            ) : (
              <SystemState tone="ok" word="Off">
                No ad-account change can be applied.
              </SystemState>
            )}
            <SwitchHistory history={data.switch_history} />
            <Link to="/actions/guardrails" className="text-sm font-medium underline">
              Change it on the Guardrails page
            </Link>
          </div>
        )}
      </QueryState>
    </Section>
  );
}

function SwitchHistory({ history }: { history: SwitchChange[] }) {
  if (history.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        The switch has never been switched: writes have been off since setup.
      </p>
    );
  }
  return (
    <Table aria-label="Master switch history">
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          <TableHead>Change</TableHead>
          <TableHead>By</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {history.map((change, index) => (
          <TableRow key={`${change.at}:${String(index)}`}>
            <TableCell>
              <UtcTime value={change.at} />
            </TableCell>
            <TableCell>
              {onOff(change.from_on)} → {onOff(change.to_on)}
            </TableCell>
            <TableCell className="whitespace-normal">{actorWords(change.actor)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

// --- the doctor report ---------------------------------------------------------------------------------

function DoctorSection() {
  const doctor = useSystemDoctor();
  return (
    <Section title="Installation report">
      <QueryState query={doctor} label="the installation report" shape="rows" count={4}>
        {(report) => {
          const warnings = report.checks.filter((c) => c.status === "warn").length;
          return (
            <div className="space-y-3">
              {report.result === "ok" ? (
                <SystemState
                  tone={warnings === 0 ? "ok" : "warn"}
                  word={
                    warnings === 0
                      ? "No server check failed"
                      : `No server check failed · ${String(warnings)} warning${warnings === 1 ? "" : "s"}`
                  }
                >
                  MIA {report.version} · build {report.build}
                </SystemState>
              ) : (
                <SystemState tone="fail" word="A check failed">
                  MIA {report.version} · build {report.build}
                </SystemState>
              )}
              <p className="text-sm text-muted-foreground">
                Checked <UtcTime value={report.checked_at} />
              </p>
              <ul aria-label="Checks" className="divide-y divide-border text-sm">
                {report.checks.map((check) => {
                  const Icon = TONE_ICON[check.status];
                  return (
                    <li
                      key={check.name}
                      data-check={check.status}
                      className="grid grid-cols-[6.5rem_1fr] gap-x-3 gap-y-0.5 py-2 sm:grid-cols-[6.5rem_12rem_1fr]"
                    >
                      <span
                        className={cn(
                          "inline-flex items-center gap-1.5 font-semibold",
                          TONE_CLASS[check.status],
                        )}
                      >
                        <Icon aria-hidden="true" className="size-4 shrink-0" />
                        {CHECK_WORD[check.status]}
                      </span>
                      <span className="font-medium">{check.name}</span>
                      <span className="col-span-2 min-w-0 break-words text-muted-foreground sm:col-span-1">
                        {visibleText(check.detail)}
                      </span>
                    </li>
                  );
                })}
              </ul>
              <Button variant="outline" onClick={() => void doctor.refetch()}>
                <RefreshCwIcon aria-hidden="true" />
                Run the checks again
              </Button>
            </div>
          );
        }}
      </QueryState>
    </Section>
  );
}
